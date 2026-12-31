SENDER = "7cb706d6-c0ef-4b88-b43c-168d48425264"
RECIPIENT = "a9e48c01-0b58-406c-8d98-441aa2c035c2"
MESSAGE = "66fbf462-eb48-479a-b0c2-52032c44fc09"
DOCUMENT = "c10574b7-cd42-473c-97a6-7a494817890a"
SIGNATURE = "05343502-8480-4bf3-a744-74f4f25d9f0d"
OTHER = "bf94f00a-8eab-4faa-ac05-b5450c882c7a"
REFERENCE = MESSAGE + ":" + DOCUMENT
ORIGINAL = b"Original received from the test counterparty.\r\n"
CMS = b"fixture detached signature"


def connection_settings():
	return {
		"adapter": "Diadoc",
		"allow_exchange": 1,
		"endpoint": "https://operator.example",
		"supported_formats": "Test",
		"exchange_sender_box": SENDER,
		"exchange_recipient_box": RECIPIENT,
	}


def operator_message(key="", *, inbound=False, delivered=False):
	sender, recipient = (RECIPIENT, SENDER) if inbound else (SENDER, RECIPIENT)
	return {
		"MessageId": MESSAGE,
		"FromBoxId": sender.replace("-", "") + "@diadoc.ru",
		"ToBoxId": recipient,
		"Entities": [{
			"EntityType": "Attachment", "EntityId": DOCUMENT, "AttachmentType": "Nonformalized",
			"DocumentInfo": {
				"EntityId": DOCUMENT, "MessageId": MESSAGE, "TypeNamedId": "Nonformalized",
				"CustomDocumentId": key, "DeliveryTimestampTicks": "638841169141027588" if delivered else 0,
			},
		}, {
			"EntityType": "Signature", "EntityId": SIGNATURE,
			"ParentEntityId": DOCUMENT, "SignerBoxId": sender,
		}],
	}
