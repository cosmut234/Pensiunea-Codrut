"""Start a separate Codex device login on Azure, display the one-time code only locally.

Run this on the owner's interactive Windows desktop. Azure receives only an
ephemeral public key and returns encrypted display data. OAuth stays on the VM.
"""
import base64
import re
import secrets
import subprocess
import shutil
import sys
import tkinter as tk
import webbrowser
from tkinter import ttk

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

SIGN_IN = "https://auth.openai.com/codex/device"
SCRIPT = """set -eu
account=/var/lib/codrut-author/.codex-gazda
if test -L "$account" || test -e "$account/auth.json"; then echo PROFILE_EXISTS; exit 0; fi
install -d -o codrut-author -g codrut-author -m 700 "$account"
unit=codrut-gazda-login-NONCE
systemd-run --quiet --collect --unit="$unit" --uid=codrut-author -p RuntimeMaxSec=960 -p NoNewPrivileges=yes -p PrivateTmp=yes -p UMask=0077 -p ProtectSystem=strict -p ProtectHome=yes -p "ReadWritePaths=$account" -p "RuntimeDirectory=$unit" -p RuntimeDirectoryMode=0700 -p 'InaccessiblePaths=-/etc/codrut-seo -/var/lib/codrut-notify -/var/lib/codrut-author/.codex' --working-directory=/tmp -E CODEX_HOME="$account" -E HOME=/var/lib/codrut-author /bin/bash -c 'exec /opt/codrut-seo/bin/codex login --device-auth > "$RUNTIME_DIRECTORY/device" 2>&1'
i=0
while test "$i" -lt 25; do
 if test -s "/run/$unit/device"; then
   code=$(python3 - "/run/$unit/device" <<'PY'
import re,sys
text=re.sub(r'\\x1b\\[[0-9;]*m','',open(sys.argv[1]).read())
m=re.search(r'(?m)^\\s*([A-Z0-9]{4,6}-[A-Z0-9]{4,6})\\s*$',text)
if m and 'https://auth.openai.com/codex/device' in text: print(m[1])
PY
)
   if test -n "$code"; then
    echo PUBLIC_KEY | base64 -d > "/run/$unit/pub.pem"
    printf 'DEVICE='
    printf '%s' "$code" | openssl pkeyutl -encrypt -pubin -inkey "/run/$unit/pub.pem" -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 | base64 -w0
    echo
    exit 0
   fi
 fi
 if ! systemctl is-active --quiet "$unit"; then echo AUTH_FAILED; exit 1; fi
 i=$((i+1))
 sleep 1
done
echo NO_DEVICE_CODE
systemctl stop "$unit"
"""


def device(group, vm):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    script = SCRIPT.replace("NONCE", secrets.token_hex(5)).replace("PUBLIC_KEY", base64.b64encode(pem).decode())
    encoded = base64.b64encode(script.encode()).decode()
    result = subprocess.run([shutil.which("az") or "az", "vm", "run-command", "invoke", "-g", group, "-n", vm,
                             "--command-id", "RunShellScript", "--scripts", f"echo {encoded} | base64 -d | bash",
                             "--query", "value[].message", "-o", "tsv", "--only-show-errors"],
                            capture_output=True, timeout=160, text=True)
    found = re.search(r"DEVICE=([A-Za-z0-9+/=]+)", result.stdout)
    if not found:
        for reason in ("PROFILE_EXISTS", "AUTH_FAILED", "NO_DEVICE_CODE"):
            if reason in result.stdout:
                raise SystemExit(reason)
        raise SystemExit("AZURE_NOT_READY")
    code = key.decrypt(base64.b64decode(found[1], validate=True), padding.OAEP(
        mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)).decode("ascii")
    if not re.fullmatch(r"[A-Z0-9]{4,6}-[A-Z0-9]{4,6}", code):
        raise SystemExit("INVALID_DEVICE_CODE")
    return code


def display(code):
    root = tk.Tk()
    root.title("Pensiunea Codruț  ·  Conectare pe Azure")
    root.resizable(False, False)
    box = ttk.Frame(root, padding=26)
    box.pack()
    ttk.Label(box, text="Conectează contul ChatGPT pentru pensiune", font=("Segoe UI", 13, "bold")).pack()
    ttk.Label(box, text="Alege contul dorit și introdu codul doar pe pagina oficială.").pack(pady=(12, 4))
    ttk.Label(box, text=SIGN_IN).pack()
    ttk.Label(box, text=code, font=("Consolas", 26, "bold")).pack(pady=18)
    ttk.Button(box, text="Deschide pagina ChatGPT", command=lambda: webbrowser.open(SIGN_IN)).pack(ipadx=15, ipady=6)
    ttk.Label(box, text="Nu trimite codul în conversație. Închide fereastra după confirmare.").pack(pady=12)
    ttk.Button(box, text="Închide", command=root.destroy).pack()
    root.update_idletasks()
    root.geometry(f"+{max(0,(root.winfo_screenwidth()-root.winfo_width())//2)}+"
                  f"{max(0,(root.winfo_screenheight()-root.winfo_height())//2)}")
    root.attributes("-topmost", True)
    root.after(3500, lambda: root.attributes("-topmost", False))
    root.after(800_000, root.destroy)
    print("DEVICE_WINDOW_OPEN", flush=True)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) != 3 or not all(re.fullmatch(r"[\w.-]+", arg) for arg in sys.argv[1:]):
        raise SystemExit("Usage: connect_azure.py GROUP VM")
    display(device(*sys.argv[1:]))
