"""Diadoc request and response handling for a signed nonformalized original."""

import base64
import json
from hashlib import sha256
from io import BytesIO
from uuid import UUID
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile


DOCUMENT_TYPE = "Nonformalized"
INLINE_CONTENT_LIMIT = 500_000
SHELF_PART_LIMIT = 3_000_000
DOCUMENT_LIMIT = 400_000_000


def _guid(value):
	if not isinstance(value, str):
		return None
	try:
		return str(UUID(value))
	except ValueError:
		return None


def box_id(value):
	return _guid(value.removesuffix("@diadoc.ru")) if isinstance(value, str) else None


def _reference(message, document):
	message, document = _guid(message), _guid(document)
	if not message or not document:
		raise InvalidExchangeResponse
	return message + ":" + document


def _split_reference(reference):
	message, _, document = (reference or "").partition(":")
	return _reference(message, document).split(":")


class InvalidExchangeResponse(RuntimeError):
	"""A package or operator response did not match the transfer."""


class DiadocProtocol:
	def __init__(self, request, *, signature_limit):
		self._request = request
		self.signature_limit = signature_limit

	def _json(self, method, path, **kwargs):
		try:
			result = json.loads(self._request(method, path, **kwargs))
		except ValueError:
			raise InvalidExchangeResponse from None
		if not isinstance(result, dict):
			raise InvalidExchangeResponse
		return result

	def _shelf_upload(self, content):
		if len(content) <= SHELF_PART_LIMIT:
			raw = self._request("POST", "V2/ShelfUpload", data=content, limit=4096)
		else:
			raw = self._request("POST", "ShelfUploadPartInit", data=content[:SHELF_PART_LIMIT], limit=4096)
		try:
			shelf = raw.decode().strip()
		except UnicodeError:
			raise InvalidExchangeResponse from None
		if not shelf or any(character.isspace() for character in shelf):
			raise InvalidExchangeResponse
		for offset in range(SHELF_PART_LIMIT, len(content), SHELF_PART_LIMIT):
			end = offset + SHELF_PART_LIMIT
			self._request(
				"POST", "ShelfUploadPart",
				params={
					"fileName": shelf, "partIndex": offset // SHELF_PART_LIMIT,
					"isLastPart": "true" if end >= len(content) else "false",
				},
				data=content[offset:end], limit=4096,
			)
		return shelf

	def submit(self, route, key, artifact, package):
		filename = artifact["name"]
		try:
			with ZipFile(BytesIO(base64.b64decode(package, validate=True))) as archive:
				if sorted(archive.namelist()) != sorted([filename, "signed-artifact"]) or (
					archive.getinfo(filename).file_size > DOCUMENT_LIMIT
					or archive.getinfo("signed-artifact").file_size > self.signature_limit
				):
					raise InvalidExchangeResponse
				content = archive.read(filename)
				signature = archive.read("signed-artifact")
		except (BadZipFile, ValueError):
			raise InvalidExchangeResponse from None
		if not content or not signature or sha256(content).hexdigest() != artifact["sha256"]:
			raise InvalidExchangeResponse
		signed = {"Signature": base64.b64encode(signature).decode("ascii")}
		if len(content) < INLINE_CONTENT_LIMIT:
			signed["Content"] = base64.b64encode(content).decode("ascii")
		else:
			signed["NameOnShelf"] = self._shelf_upload(content)
		reply = self._json(
			"POST", "V3/PostMessage", params={"operationId": key},
			body={
				"FromBoxId": route["sender"],
				"ToBoxId": route["recipient"],
				"DocumentAttachments": [{
					"TypeNamedId": DOCUMENT_TYPE, "SignedContent": signed, "CustomDocumentId": key,
					"Metadata": [{"Key": "FileName", "Value": filename}],
				}],
			},
		)
		message_id, _entities, document_id, _info = self._document(reply, route, key=key)
		return {"status": "Pending", "remote_id": _reference(message_id, document_id)}

	def _document(self, reply, route, *, message=None, document=None, key=None):
		message_id = _guid(reply.get("MessageId"))
		pair = (box_id(reply.get("FromBoxId")), box_id(reply.get("ToBoxId")))
		outbound = (route["sender"], route["recipient"])
		if (
			not message_id or (message and message_id != message)
			or pair not in ({outbound} if key else {outbound, outbound[::-1]})
			or reply.get("IsDraft") or reply.get("IsDeleted")
		):
			raise InvalidExchangeResponse
		entities = reply.get("Entities")
		if not isinstance(entities, list):
			raise InvalidExchangeResponse
		matches = []
		for entity in entities:
			if not isinstance(entity, dict) or entity.get("EntityType") != "Attachment":
				continue
			info = entity.get("DocumentInfo")
			entity_id = _guid(entity.get("EntityId"))
			if (
				not isinstance(info, dict) or info.get("TypeNamedId") != DOCUMENT_TYPE
				or not entity_id or _guid(info.get("EntityId")) != entity_id
				or _guid(info.get("MessageId")) != message_id
				or (document and entity_id != document) or (key and info.get("CustomDocumentId") != key)
			):
				continue
			if entity.get("IsEncryptedContent") or info.get("IsEncryptedContent") or info.get("IsDeleted"):
				raise InvalidExchangeResponse
			matches.append((entity_id, info))
		if len(matches) != 1:
			raise InvalidExchangeResponse
		document_id, info = matches[0]
		return message_id, entities, document_id, info

	def _message(self, box, message, document, *, original_signature=False):
		params = {"boxId": box, "messageId": message, "entityId": document}
		if original_signature:
			params["originalSignature"] = "true"
		return self._json("GET", "V6/GetMessage", params=params)

	def status(self, route, key, remote_id):
		if not remote_id:
			raise InvalidExchangeResponse
		message, document = _split_reference(remote_id)
		reply = self._message(route["sender"], message, document)
		_, entities, _, info = self._document(reply, route, message=message, document=document, key=key)
		receipt = {
			"sender": route["sender"], "recipient": route["recipient"],
			"message": message, "document": document,
		}
		ticks = info.get("DeliveryTimestampTicks")
		if str(ticks).isascii() and str(ticks).isdecimal() and 0 < int(ticks) < 2**63:
			return {"status": "Delivered", "remote_id": remote_id, "receipt": {
				**receipt, "delivery_timestamp_ticks": str(ticks),
			}}
		for entity in entities:
			if (isinstance(entity, dict) and entity.get("AttachmentType") == "DeliveryFailureNotification"
				and _guid(entity.get("ParentEntityId")) == document
				and _guid(entity.get("NotDeliveredEventId")) == message
				and (failure_id := _guid(entity.get("EntityId")))
			):
				return {"status": "Rejected", "remote_id": remote_id, "receipt": {
					**receipt, "delivery_failure": failure_id,
				}}
		return {"status": "Pending", "remote_id": remote_id}

	def _entity_bytes(self, box, message, entity, limit):
		return self._request(
			"GET", "V4/GetEntityContent",
			params={"boxId": box, "messageId": message, "entityId": entity}, limit=limit,
		)

	def receive(self, route, args, *, limit):
		box = route["sender"]
		message, document = _split_reference(args["remote_id"])
		reply = self._message(box, message, document, original_signature=True)
		_, entities, _, _info = self._document(reply, route, message=message, document=document)
		signatures = [
			_guid(entity.get("EntityId"))
			for entity in entities
			if isinstance(entity, dict) and entity.get("EntityType") == "Signature"
			and _guid(entity.get("ParentEntityId")) == document
			and box_id(entity.get("SignerBoxId")) == route["recipient"]
			and not entity.get("IsApprovementSignature")
		]
		if len(signatures) != 1 or not signatures[0]:
			raise InvalidExchangeResponse
		content = self._entity_bytes(box, message, document, limit)
		if not content or sha256(content).hexdigest() != args["payload_sha256"]:
			raise InvalidExchangeResponse
		signature = self._entity_bytes(box, message, signatures[0], limit)
		if not signature or len(content) + len(signature) > limit:
			raise InvalidExchangeResponse
		result = BytesIO()
		with ZipFile(result, "w", ZIP_DEFLATED) as archive:
			archive.writestr(args["payload_name"], content)
			archive.writestr("signed-artifact", signature)
		if result.tell() > limit:
			raise InvalidExchangeResponse
		return {"package": base64.b64encode(result.getvalue()).decode("ascii")}
