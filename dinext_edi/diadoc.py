"""Bind the Diadoc transport to the Dinext electronic signature interface."""

import frappe
import requests
from frappe import _

from dinext_common.dinext_electronic_signature import external, providers

from .diadoc_protocol import DiadocProtocol, InvalidExchangeResponse, box_id


class Diadoc:
	can_repeat_submission = True
	requires_expected_artifact = True

	def __init__(self, config):
		self.config = config

	def exchange_route(self):
		sender = box_id(self.config.get("exchange_sender_box"))
		recipient = box_id(self.config.get("exchange_recipient_box"))
		if not sender or not recipient or sender == recipient or not self.config.endpoint:
			frappe.throw(_("Enter the service URL and two different document exchange box IDs."))
		if self.config.get("transfer_mode") == "Digest Only":
			frappe.throw(_("This document exchange connection needs the original file."))
		if not self.config.get("supported_formats"):
			frappe.throw(_("Specify the signature formats accepted by this document exchange connection."))
		providers.safe_url(self.config.endpoint)
		return {
			"endpoint": self.config.endpoint.rstrip("/"),
			"sender": sender,
			"recipient": recipient,
			"test_only": bool(self.config.get("test_only")),
		}

	def supports_exchange_package(self, manifest):
		return (
			(manifest.get("artifact") or {}).get("type") == "Detached Original"
			and manifest.get("format") in providers._identifiers(self.config.get("supported_formats"))
			and not manifest.get("require_mandate")
			and not (manifest.get("authority") or {}).get("mandate")
		)

	def exchange(self, action, query, args):
		route = self.exchange_route()
		transport = DiadocProtocol(self._request, signature_limit=providers.MAX_SIGNATURE)
		try:
			if action == "submit":
				manifest = frappe.parse_json(query.manifest)
				if self.supports_exchange_package(manifest):
					return transport.submit(route, query.name, manifest["artifact"], args["package"])
			if action == "status":
				return transport.status(route, query.name, args.get("remote_id"))
			if action == "receive" and args["artifact_type"] == "Detached Original":
				return transport.receive(route, args, limit=external._limit())
		except InvalidExchangeResponse as error:
			raise providers.Unavailable from error
		raise providers.Unavailable

	def _request(self, method, path, *, params=None, body=None, data=None, limit=providers.MAX_SIGNATURE):
		credential = self.config.get_password("token", raise_exception=False)
		if not credential:
			raise providers.Unavailable
		endpoint = self.config.endpoint.rstrip("/")
		url = providers.safe_url(endpoint)
		headers = {"Authorization": "Bearer " + credential, "Cache-Control": "no-store"}
		headers["Accept"] = "application/json" if path in {"V3/PostMessage", "V6/GetMessage"} else "*/*"
		if data is not None:
			headers["Content-Type"] = "application/octet-stream"
		try:
			providers.require_public_host(url)
			with requests.Session() as session:
				session.trust_env = False
				with session.request(
					method, endpoint + "/" + path, params=params, headers=headers, json=body, data=data,
					timeout=self.config.timeout, allow_redirects=False, stream=True,
				) as response:
					if not 200 <= response.status_code < 300:
						raise providers.Unavailable
					payload = response.raw.read(limit + 1, decode_content=True)
					if len(payload) > limit:
						raise providers.Unavailable
					return payload
		except (OSError, ValueError, requests.RequestException):
			raise providers.Unavailable from None
