[Русский](README.ru.md)

<p align="center">
  <a href="https://dinext.pro"><img src="docs/assets/readme/dinext-logo.png" alt="Dinext" width="128"></a>
</p>
<h1 align="center">Dinext EDI</h1>

<hr>

<p align="center">Operator adapters for exchanging signed documents in Dinext. The first integration uses Kontur.Diadoc.</p>

<p align="center">
  <img src="docs/assets/readme/overview.png" alt="Reviewing a test signature in Dinext Desk" width="960">
</p>
<p align="center"><sub>Dinext Desk shows the evidence for an incoming test document before recording the signature.</sub></p>

<p align="center">
  <a href="https://dinext.pro">Website</a> · <a href="https://docs.dinext.ru">Documentation</a>
</p>

## 📖 Overview

Dinext EDI registers the `Diadoc` exchange adapter in Dinext Electronic Signature. The first exchange profile carries a nonformalized original file and its detached signature. Dinext records delivery and signature verification against the source record or DMS revision.

## ✨ Features

- Submit the original file and signature to the configured counterparty. Use Diadoc's shelf for larger files.
- Reconcile delivery and rejection with the message and document IDs. Retry a lost submission response with the same operation ID.
- Download the original file and signature for a matching route. The signing profile verifies the evidence before Dinext records it.

## ✅ Requirements

- Frappe v15 and Dinext Common with support for electronic signature exchange.
- Two authorized Diadoc boxes and an OAuth access token for the selected environment. Use the operator's test environment for acceptance.

## 🚀 Installation

From an existing Bench with Dinext Common installed on your site, run the following commands.

```bash
bench get-app https://github.com/Dinext-pro/dinext-edi.git
bench --site localhost install-app dinext_edi
```

## 🔧 Configuration

1. In **Electronic Signature Provider**, select **Diadoc** and enable **Enable Document Exchange**. Enter the service URL, sender and recipient box IDs and the detached signature formats for this connection. Store the OAuth access token in **Token**.
2. In **Electronic Signature Profile**, select **Detached Original** as the external artifact and choose the Diadoc connection in **Exchange Provider**. Select the signing provider and applicable verification policy.
3. Allow original-file transfer in the signature policy for the records included in the exchange. Mark the connection as a test provider when using the test environment.

## 🛠️ Usage

Open the signature history, select a verified signature and choose **Send with Document Exchange**. Review the recipient and confirm the transfer. Use the same operation to check delivery after a timeout. For an incoming document, provide the message and document IDs and review the exact package before recording the signature.

```mermaid
sequenceDiagram
  participant U as Desk user
  participant ES as Dinext Electronic Signature
  participant EDI as Dinext EDI
  participant O as Diadoc
  U->>ES: Confirm signed original and recipient
  ES->>EDI: Submit the verified package
  EDI->>O: Send file and detached signature
  O-->>EDI: Return message and document IDs
  ES->>EDI: Reconcile delivery
  EDI->>O: Read delivery status
  EDI-->>ES: Return the matching receipt
```

## 📦 Technologies and source layout

| Path | Purpose |
| --- | --- |
| `dinext_edi/hooks.py` | Frappe app metadata and adapter registration |
| `dinext_edi/diadoc.py` | Diadoc connection through the existing Dinext exchange interface |
| `dinext_edi/diadoc_protocol.py` | Operator messages, file transfer and delivery reconciliation |
| `dinext_edi/tests/` | Transport and server tests |
| `dinext_edi/translations/` | Interface translations |
| `.github/` | Repository and CI configuration |

## 🤝 Development

Submit changes through a pull request to `develop`. Run the server tests on a Bench with Dinext Common and Dinext EDI installed.

```bash
bench --site localhost run-tests --app dinext_edi
```

From the repository checkout, run `python -m unittest dinext_edi.tests.test_protocol` to check the Diadoc protocol without a site.

## 📄 Documentation

Operator access and test boxes are described in the Diadoc documentation. [Test environment](https://developer.kontur.ru/doc/diadoc-api/howtostart/staging)

## License

[GNU General Public License v3.0](LICENSE)
