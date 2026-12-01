"""Cifra uma página HTML com senha (PBKDF2-SHA256 250k + AES-256-GCM).
Uso: python encrypt_page.py entrada.html saida.html  (senha na variável de ambiente HUB_PASS)
A página gerada pede a senha e decifra no navegador (WebCrypto).
"""
import base64, os, sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

ITER = 250_000

def main(src, dst):
    pw = os.environ.get("HUB_PASS")
    if not pw:
        sys.exit("Defina HUB_PASS")
    html = open(src, encoding="utf-8").read().encode("utf-8")
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(hashes.SHA256(), 32, salt, ITER).derive(pw.encode())
    ct = AESGCM(key).encrypt(iv, html, None)
    b = lambda x: base64.b64encode(x).decode()
    page = TEMPLATE.replace("%SALT%", b(salt)).replace("%IV%", b(iv)).replace("%CT%", b(ct)).replace("%ITER%", str(ITER))
    open(dst, "w", encoding="utf-8").write(page)
    print("ok", dst, len(page))

TEMPLATE = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Hub D2C Coco Rock</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#4F5F1E;font-family:system-ui,sans-serif;color:#22261A}
form{background:#F7F6F0;padding:28px;border-radius:14px;width:min(360px,calc(100% - 32px));box-shadow:0 10px 30px rgba(0,0,0,.25)}
h1{font-size:18px;margin:0 0 4px}p{margin:0 0 16px;color:#6B7060;font-size:13px}
input{width:100%;box-sizing:border-box;padding:11px;border:1px solid #CFCBB8;border-radius:8px;font-size:15px}
button{margin-top:12px;width:100%;padding:11px;border:0;border-radius:8px;background:#91A93E;color:#fff;font-size:15px;cursor:pointer}
#e{color:#C2571A;font-size:13px;min-height:18px;margin-top:8px}</style></head><body>
<form id="f"><h1>Hub D2C Coco Rock</h1><p>Acesso restrito. Digite a senha.</p>
<input id="p" type="password" autocomplete="current-password" autofocus><button>Entrar</button><div id="e"></div></form>
<script>
const S="%SALT%",I="%IV%",C="%CT%",N=%ITER%;
const u=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function open_(pw){const k0=await crypto.subtle.importKey("raw",new TextEncoder().encode(pw),"PBKDF2",false,["deriveKey"]);
const k=await crypto.subtle.deriveKey({name:"PBKDF2",salt:u(S),iterations:N,hash:"SHA-256"},k0,{name:"AES-GCM",length:256},false,["decrypt"]);
const pt=await crypto.subtle.decrypt({name:"AES-GCM",iv:u(I)},k,u(C));const h=new TextDecoder().decode(pt);
try{sessionStorage.setItem("hubpw",pw)}catch(_){}document.open();document.write(h);document.close();}
document.getElementById("f").onsubmit=async e=>{e.preventDefault();try{await open_(document.getElementById("p").value)}catch(_){document.getElementById("e").textContent="Senha incorreta."}};
try{const s=sessionStorage.getItem("hubpw");if(s)open_(s).catch(()=>{})}catch(_){}
</script></body></html>"""

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
