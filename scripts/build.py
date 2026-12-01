"""Monta o painel: decifra template.enc, injeta auto.json no bloco DATA e gera index.html cifrado.
Uso: python build.py template.enc auto.json index.html   (senha em HUB_PASS)
Também: python build.py --seal fonte.html template.enc   (cifra a fonte como modelo)
"""
import base64, json, os, sys, datetime as dt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
sys.path.insert(0, os.path.dirname(__file__))
from encrypt_page import TEMPLATE, ITER

PW = os.environ["HUB_PASS"].encode()
key = lambda salt: PBKDF2HMAC(hashes.SHA256(), 32, salt, ITER).derive(PW)
b64, unb = (lambda x: base64.b64encode(x).decode()), base64.b64decode


def seal(src, dst):
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(key(salt)).encrypt(iv, open(src, "rb").read(), None)
    json.dump({"s": b64(salt), "i": b64(iv), "c": b64(ct)}, open(dst, "w"))


def unseal(path):
    d = json.load(open(path))
    return AESGCM(key(unb(d["s"]))).decrypt(unb(d["i"]), unb(d["c"]), None).decode("utf-8")


def build(tpl, auto_path, out):
    html = unseal(tpl)
    a, b = html.index("/*DATA*/") + len("/*DATA*/"), html.index("/*ENDDATA*/")
    data = json.loads(html[a:b])
    if os.path.exists(auto_path):
        data["auto"] = json.load(open(auto_path, encoding="utf-8"))
        data["atualizado_em"] = data["auto"]["gerado_em"]
    html = html[:a] + json.dumps(data, ensure_ascii=False) + html[b:]
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(key(salt)).encrypt(iv, html.encode("utf-8"), None)
    page = TEMPLATE.replace("%SALT%", b64(salt)).replace("%IV%", b64(iv)).replace("%CT%", b64(ct)).replace("%ITER%", str(ITER))
    open(out, "w", encoding="utf-8").write(page)
    print("painel montado")


if __name__ == "__main__":
    if sys.argv[1] == "--seal":
        seal(sys.argv[2], sys.argv[3])
    else:
        build(*sys.argv[1:4])
