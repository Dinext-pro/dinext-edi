import base64
import json
import unittest
from hashlib import sha256
from io import BytesIO
from unittest.mock import Mock, patch
from zipfile import ZipFile

from dinext_edi import diadoc_protocol
from dinext_edi.tests.operator_fixtures import CMS, DOCUMENT, MESSAGE, ORIGINAL, OTHER, RECIPIENT, REFERENCE, SENDER, SIGNATURE, operator_message


class TestDiadocProtocol(unittest.TestCase):
	def setUp(self):
		self.request = Mock()
		self.adapter = diadoc_protocol.DiadocProtocol(self.request, signature_limit=4096)
		self.route = {"sender": SENDER, "recipient": RECIPIENT}

	def test_large_payload_is_uploaded_in_order_to_one_private_shelf(self):
		content = b"first  middle last"
		with (
			patch.object(diadoc_protocol, "SHELF_PART_LIMIT", 6),
			patch.object(self.adapter, "_request", side_effect=[b"id/filename", b"", b""]) as request,
		):
			self.assertEqual(self.adapter._shelf_upload(content), "id/filename")
		calls = request.call_args_list
		self.assertEqual([call.args[1] for call in calls], [
			"ShelfUploadPartInit", "ShelfUploadPart", "ShelfUploadPart",
		])
		self.assertEqual(b"".join(call.kwargs["data"] for call in calls), content)
		self.assertEqual(calls[1].kwargs["params"], {
			"fileName": "id/filename", "partIndex": 1, "isLastPart": "false",
		})
		self.assertEqual(calls[2].kwargs["params"]["partIndex"], 2)
		self.assertEqual(calls[2].kwargs["params"]["isLastPart"], "true")

	def test_missing_and_unrelated_transport_notifications_do_not_prove_delivery(self):
		route = self.route
		message = operator_message("test-key")
		row = {
			"EntityType": "Attachment", "AttachmentType": "DeliveryFailureNotification", "EntityId": OTHER,
			"ParentEntityId": DOCUMENT, "NotDeliveredEventId": OTHER,
		}
		message["Entities"].append(row)
		with patch.object(self.adapter, "_message", return_value=message):
			self.assertEqual(self.adapter.status(route, "test-key", REFERENCE)["status"], "Pending")
			row["NotDeliveredEventId"] = MESSAGE
			rejected = self.adapter.status(route, "test-key", REFERENCE)
		self.assertEqual(rejected["status"], "Rejected")
		self.assertEqual(rejected["receipt"]["delivery_failure"], OTHER)

	def test_submission_carries_the_same_signature_and_original_bytes(self):
		key = "test-key"
		filename = "agreement.pdf"
		buffer = BytesIO()
		with ZipFile(buffer, "w") as archive:
			archive.writestr(filename, ORIGINAL)
			archive.writestr("signed-artifact", CMS)
		self.request.return_value = json.dumps(operator_message(key)).encode()
		result = self.adapter.submit(
			self.route,
			key,
			{"name": filename, "sha256": sha256(ORIGINAL).hexdigest()},
			base64.b64encode(buffer.getvalue()).decode(),
		)
		self.assertEqual(result, {"status": "Pending", "remote_id": REFERENCE})
		self.assertEqual(self.request.call_args.args, ("POST", "V3/PostMessage"))
		args = self.request.call_args.kwargs
		self.assertEqual(args["params"], {"operationId": key})
		attachment, = args["body"]["DocumentAttachments"]
		self.assertEqual(attachment["CustomDocumentId"], key)
		self.assertEqual(base64.b64decode(attachment["SignedContent"]["Content"]), ORIGINAL)
		self.assertEqual(base64.b64decode(attachment["SignedContent"]["Signature"]), CMS)

	def test_receive_uses_the_recipient_box_and_returns_the_exact_package(self):
		self.request.side_effect = [json.dumps(operator_message(inbound=True)).encode(), ORIGINAL, CMS]
		args = {"remote_id": REFERENCE, "payload_name": "agreement.pdf", "payload_sha256": sha256(ORIGINAL).hexdigest()}
		result = self.adapter.receive(self.route, args, limit=4096)
		calls = self.request.call_args_list
		self.assertEqual(calls[0].kwargs["params"], {
			"boxId": SENDER, "entityId": DOCUMENT, "messageId": MESSAGE, "originalSignature": "true",
		})
		self.assertEqual([call.kwargs["params"]["entityId"] for call in calls[1:]], [DOCUMENT, SIGNATURE])
		with ZipFile(BytesIO(base64.b64decode(result["package"]))) as archive:
			self.assertEqual(archive.read("agreement.pdf"), ORIGINAL)
			self.assertEqual(archive.read("signed-artifact"), CMS)
