"""Um arquivo que existe em todo sistema e nunca está nas pastas autorizadas."""

from omnivision import host

SYSTEM_FILE = "C:/Windows/win.ini" if host.WINDOWS else "/etc/passwd"
