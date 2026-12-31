app_name = "dinext_edi"
app_title = "Dinext EDI"
app_publisher = "Dinext"
app_description = "Electronic document exchange adapters for Dinext"
app_email = "ikhmel@dinext.ru"
app_license = "GPL-3.0-only"

required_apps = ["dinext_common"]

electronic_signature_providers = {"Diadoc": "dinext_edi.diadoc.Diadoc"}
