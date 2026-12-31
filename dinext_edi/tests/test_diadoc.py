import base64
import json
import unittest
from importlib.util import find_spec
from io import BytesIO
from unittest.mock import Mock, patch
from zipfile import ZipFile

import frappe

from dinext_edi.tests.operator_fixtures import CMS, DOCUMENT, MESSAGE, ORIGINAL, OTHER, RECIPIENT, REFERENCE, SENDER, SIGNATURE, connection_settings, operator_message


def _has_signature_exchange():
	try:
		return find_spec("dinext_common.dinext_electronic_signature.exchange") is not None
	except ModuleNotFoundError as error:
		if error.name != "dinext_common.dinext_electronic_signature":
			raise
		return False


SIGNATURE_EXCHANGE = _has_signature_exchange()
if SIGNATURE_EXCHANGE:
	from dinext_common.dinext_electronic_signature import api, exchange, external, ledger, output, providers, schema
	from dinext_common.tests.electronic_signature_ui import DT, POLICY
	from dinext_common.tests.test_electronic_signature import LocalSite, SyntheticProvider
	from dinext_common.tests.test_signature_external import verify_external

	from dinext_edi import diadoc
else:
	LocalSite = unittest.TestCase


class TestRegistration(unittest.TestCase):
	def test_diadoc_is_registered_by_dinext_edi(self):
		registered = frappe.get_hooks("electronic_signature_providers", default={})
		self.assertEqual(registered.get("Diadoc"), ["dinext_edi.diadoc.Diadoc"])


@unittest.skipUnless(SIGNATURE_EXCHANGE, "Requires Dinext Common with signature exchange")
class TestDiadocAdapter(unittest.TestCase):
	def setUp(self):
		self.adapter = diadoc.Diadoc(frappe._dict(**connection_settings()))

	def test_only_configured_detached_original_formats_can_leave_the_site(self):
		manifest = {"artifact": {"type": "Detached Original"}, "format": "Test"}
		accepts = self.adapter.supports_exchange_package
		self.assertTrue(accepts(manifest))
		self.assertFalse(accepts({**manifest, "format": "Unknown"}))
		self.assertFalse(accepts({**manifest, "artifact": {"type": "Embedded PDF"}}))
		self.assertFalse(accepts({**manifest, "require_mandate": 1}))
		self.assertFalse(accepts({**manifest, "authority": {"mandate": "fixture"}}))

	def test_http_never_follows_redirects_or_uses_the_environment_proxy(self):
		config = Mock(endpoint="https://operator.example", timeout=5)
		config.get_password.return_value = "fixture-token"
		adapter = diadoc.Diadoc(config)
		with (
			patch.object(providers, "require_public_host") as public_host,
			patch.object(diadoc.requests, "Session") as open_session,
		):
			session = open_session.return_value.__enter__.return_value
			response = session.request.return_value.__enter__.return_value
			response.status_code = 302
			with self.assertRaises(providers.Unavailable):
				adapter._request("GET", "V6/GetMessage")
			self.assertFalse(session.trust_env)
			self.assertFalse(session.request.call_args.kwargs["allow_redirects"])
			response.raw.read.assert_not_called()
			public_host.assert_called_once()


@unittest.skipUnless(SIGNATURE_EXCHANGE, "Requires Dinext Common with signature exchange")
class TestSignatureDiadoc(LocalSite):
	def _setup_package(self):
		self.update_rule(signing_content="Attachments", fields_list="")
		doc = self.example()
		frappe.get_doc(
			doctype="File", file_name="es-diadoc-contract.txt", is_private=1, content=ORIGINAL,
			attached_to_doctype=DT, attached_to_name=doc.name,
		).insert()
		profile = self.foreign("Local")
		connection = frappe.get_doc(
			doctype=schema.PROVIDER, title="ES Diadoc " + frappe.generate_hash(length=10), **connection_settings()
		).insert()
		profile.external_artifact = "Detached Original"
		profile.exchange_provider = connection.name
		profile.save()
		rule = frappe.get_doc(schema.POLICY, POLICY)
		rule.update({"allow_external_signatures": 1, "allow_transfer": 1})
		rule.save()
		authority = frappe.get_doc(
			doctype=schema.AUTHORITY, title="ES Diadoc signer " + frappe.generate_hash(length=8), enabled=1,
			user=frappe.session.user, scope=DT, side="Organization", company="",
			basis="Test Role", certificate_id="A35",
		).insert()
		self.addCleanup(frappe.clear_document_cache, schema.POLICY, POLICY)
		self.addCleanup(frappe.clear_document_cache, schema.PROFILE, profile.name)
		return (DT, doc.name, profile.name, authority.name), connection

	def test_package_remains_available_when_the_transport_is_missing(self):
		args, connection = self._setup_package()
		with patch.object(SyntheticProvider, "verify_artifact", new=verify_external, create=True):
			signature = external.receive(*args, CMS)["signature"]
		registry = schema._registry

		def without_edi(hook):
			implementations = registry(hook)
			if hook == "electronic_signature_providers":
				implementations.pop("Diadoc", None)
			return implementations

		with patch.object(schema, "_registry", side_effect=without_edi), patch("frappe.enqueue") as enqueue:
			[history] = api.details(*args[:2])["history"]
			self.assertNotIn("exchange_provider", history)
			output.package(signature)
			with ZipFile(BytesIO(frappe.local.response.filecontent)) as archive:
				manifest = json.loads(archive.read("manifest.json"))
				self.assertEqual(archive.read("signed-payload/" + manifest["artifact"]["name"]), ORIGINAL)
				self.assertEqual(archive.read("detached.sig"), CMS)
			with self.assertRaises(frappe.ValidationError):
				exchange.send(signature, connection.name)
			enqueue.assert_not_called()

	def test_lost_reply_reuses_same_send_and_records_one_document_delivery(self):
		args, connection = self._setup_package()
		with patch.object(SyntheticProvider, "verify_artifact", new=verify_external, create=True):
			signature = external.receive(*args, CMS)["signature"]
		offer = api.details(*args[:2])["history"][0]
		self.assertEqual(offer["exchange_recipient"], RECIPIENT)
		confirmation = offer["exchange_confirmation"]
		submitted = []

		def operator(method, path, *, params=None, body=None, **kwargs):
			if path == "V3/PostMessage":
				self.assertEqual(method, "POST")
				self.assertEqual((body["FromBoxId"], body["ToBoxId"]), (SENDER, RECIPIENT))
				attachment, = body["DocumentAttachments"]
				key = params["operationId"]
				self.assertEqual(attachment["CustomDocumentId"], key)
				self.assertEqual(attachment["TypeNamedId"], "Nonformalized")
				self.assertEqual(base64.b64decode(attachment["SignedContent"]["Content"]), ORIGINAL)
				self.assertEqual(base64.b64decode(attachment["SignedContent"]["Signature"]), CMS)
				submitted.append(key)
				if len(submitted) == 1:
					raise providers.Unavailable
				return json.dumps(operator_message(key)).encode()
			self.assertEqual(path, "V6/GetMessage")
			self.assertEqual(params, {"boxId": SENDER, "messageId": MESSAGE, "entityId": DOCUMENT})
			return json.dumps(operator_message(submitted[0], delivered=True)).encode()

		with patch.object(diadoc.Diadoc, "_request", side_effect=operator) as http, patch("frappe.enqueue"):
			with self.assertRaises(frappe.ValidationError):
				exchange.send(signature, connection.name)
			with self.assertRaises(frappe.ValidationError):
				exchange.send(signature, connection.name, "obsolete review")
			http.assert_not_called()
			request = exchange.send(signature, connection.name, confirmation)["request"]
			self.assertEqual(exchange.send(signature, connection.name, confirmation)["request"], request)
			self.assertEqual(exchange.reconcile(request)["delivery"], "Pending")
			self.assertIsNone(exchange.status(request)["remote_id"] or None)
			self.assertEqual(exchange.reconcile(request)["delivery"], "Pending")
			self.assertEqual(exchange.status(request)["remote_id"], REFERENCE)
			self.assertEqual(exchange.reconcile(request)["delivery"], "Delivered")
			self.assertIsNone(exchange.reconcile(request))
			self.assertEqual(http.call_count, 3)
		self.assertEqual(submitted[0], submitted[1])
		self.assertEqual(exchange.status(request)["status"], "Completed")
		record, request_data = exchange._data(request)
		receipt, = frappe.get_all(ledger.AUDIT, filters={
			"event": "Exchange receipt", "reference_id": request_data["source"],
		}, pluck="details")
		proof = frappe.parse_json(receipt)["receipt"]
		self.assertEqual((proof["message"], proof["document"], proof["recipient"]), (MESSAGE, DOCUMENT, RECIPIENT))
		self.assertEqual(
			frappe.parse_json(record.output)["receipt_sha256"], ledger.checksum(ledger.canonical(proof).encode())
		)
		history = api.details(*args[:2])["history"][0]
		self.assertEqual((history["exchange_status"], history["exchange_reference"]), ("Delivered", REFERENCE))

	def test_queued_file_is_not_redirected_to_a_changed_recipient(self):
		args, connection = self._setup_package()
		with patch.object(SyntheticProvider, "verify_artifact", new=verify_external, create=True):
			signature = external.receive(*args, CMS)["signature"]
		confirmation = api.details(*args[:2])["history"][0]["exchange_confirmation"]
		with patch.object(diadoc.Diadoc, "_request") as http, patch("frappe.enqueue"):
			request = exchange.send(signature, connection.name, confirmation)["request"]
			connection.exchange_recipient_box = OTHER
			connection.save()
			with self.assertRaises(frappe.ValidationError):
				exchange.send(signature, connection.name, confirmation)
			self.assertIsNone(exchange.reconcile(request))
			http.assert_not_called()
		self.assertEqual(exchange.status(request)["status"], "Cancelled")

	def test_receive_rejects_other_boxes_documents_and_payloads_before_verification(self):
		args, _connection = self._setup_package()
		message = operator_message(inbound=True)
		content = ORIGINAL
		material = CMS

		def operator(method, path, *, params=None, **kwargs):
			self.assertEqual(method, "GET")
			self.assertEqual((params["boxId"], params["messageId"]), (SENDER, MESSAGE))
			if path == "V6/GetMessage":
				self.assertEqual(params["originalSignature"], "true")
				return json.dumps(message).encode()
			self.assertEqual(path, "V4/GetEntityContent")
			return {DOCUMENT: content, SIGNATURE: material}[params["entityId"]]

		with (
			patch.object(diadoc.Diadoc, "_request", side_effect=operator),
			patch.object(
				SyntheticProvider, "verify_artifact", autospec=True, side_effect=verify_external
			) as verifier,
		):
			with self.assertRaises(frappe.ValidationError):
				exchange.receive(*args, MESSAGE + ":" + OTHER, 1)
			message["Entities"][1]["SignerBoxId"] = OTHER
			with self.assertRaises(frappe.ValidationError):
				exchange.receive(*args, REFERENCE, 1)
			message["Entities"][1]["SignerBoxId"] = RECIPIENT
			content = b"Changed file"
			with self.assertRaises(frappe.ValidationError):
				exchange.receive(*args, REFERENCE, 1)
			verifier.assert_not_called()
			content = ORIGINAL
			material = b"Unverified signature"
			self.assertEqual(exchange.receive(*args, REFERENCE, 1)["result"], "Invalid")
			material = CMS
			review = exchange.receive(*args, REFERENCE, 1)
			self.assertEqual(review["result"], "Valid")
			proof = exchange.receive(*args, REFERENCE, review_id=review["review_id"])
			self.assertEqual(proof["result"], "Valid")
			self.assertEqual(verifier.call_args.args[2:], (ORIGINAL, CMS))
