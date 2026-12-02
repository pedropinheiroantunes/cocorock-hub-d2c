"""Diagnóstico do caminho do rastreio (Shopify x Yever). Só leitura.
Grava diag.enc cifrado com HUB_PASS (dados pessoais removidos). Log público mostra só o status."""
import json, os, sys, re, base64, urllib.request, urllib.parse, urllib.error, datetime as dt
now = dt.datetime.now(dt.timezone(dt.timedelta(hours=-3)))
def http(method, url, headers=None, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

PII = re.compile(r"(^|_)(nome|name|first_name|last_name|email|e_mail|phone|telefone|celular|whatsapp|cpf|cnpj|document|documento|street|rua|logradouro|address1|address2|complement|complemento|neighborhood|bairro|zip|zipcode|cep|ip|birth|nascimento|token|password|card)($|_)", re.I)
def red(x):
    if isinstance(x, dict):
        return {k: ("<removido>" if PII.search(k) and not isinstance(v, (dict, list)) else red(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [red(i) for i in x]
    return x

out, st = {}, {}

def shopify():
    shop = os.environ["SHOPIFY_SHOP"].strip()
    base = f"https://{shop}.myshopify.com/admin"
    form = urllib.parse.urlencode({"client_id": os.environ["SHOPIFY_CLIENT_ID"].strip(), "client_secret": os.environ["SHOPIFY_CLIENT_SECRET"].strip(), "grant_type": "client_credentials"}).encode()
    req = urllib.request.Request(f"{base}/oauth/access_token", data=form, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    tok = json.loads(urllib.request.urlopen(req, timeout=60).read().decode())["access_token"]
    H = {"X-Shopify-Access-Token": tok}
    gql = lambda q, v=None: http("POST", f"{base}/api/2026-10/graphql.json", H, {"query": q, "variables": v or {}})
    r = {}
    r["escopos"] = gql("{currentAppInstallation{accessScopes{handle}}}")
    r["locais"] = gql("{locations(first:10){nodes{name isActive fulfillsOnlineOrders}}}")
    try:
        r["apps"] = gql("{appInstallations(first:50){nodes{app{title developerName}}}}")
    except Exception as e:
        r["apps"] = str(e)[:200]
    since = (now - dt.timedelta(days=45)).strftime("%Y-%m-%d")
    q = """query($c:String,$q:String){orders(first:100,after:$c,query:$q,sortKey:CREATED_AT,reverse:true){
      pageInfo{hasNextPage endCursor}
      nodes{name createdAt processedAt cancelledAt sourceName sourceIdentifier app{name} tags note
        displayFinancialStatus displayFulfillmentStatus customAttributes{key value}
        shippingAddress{city provinceCode}
        shippingLines(first:3){nodes{title code source carrierIdentifier}}
        fulfillments(first:5){createdAt updatedAt status displayStatus service{serviceName handle} trackingInfo{company number url}}
        fulfillmentOrders(first:5){nodes{status assignedLocation{name} fulfillAt}}
        metafields(first:20){nodes{namespace key value}}}}}"""
    orders, cur = [], None
    for _ in range(5):
        d = gql(q, {"c": cur, "q": f"created_at:>={since}"})
        if "errors" in d:
            r["erro_pedidos"] = d["errors"]; break
        d = d["data"]["orders"]; orders += d["nodes"]
        if not d["pageInfo"]["hasNextPage"]: break
        cur = d["pageInfo"]["endCursor"]
    r["pedidos"] = orders
    return r

def yever():
    H = {"Authorization": "Bearer " + os.environ["YEVER_API_TOKEN"].strip(), "Accept": "application/json"}
    b = "https://api.yever.com.br/api/v1"
    r = {}
    for path in ("order/list", "order/list?page=2", "order/list?status=paid", "shipping/list", "integration/list", "webhook/list", "tracking/list"):
        try:
            r[path] = http("GET", f"{b}/{path}", H)
        except urllib.error.HTTPError as e:
            r[path] = f"HTTP {e.code}: " + e.read().decode(errors="ignore")[:300]
        except Exception as e:
            r[path] = type(e).__name__
    # detalhe de 3 pedidos
    try:
        lst = r["order/list"].get("data", [])
        ids = [o.get("id") or o.get("code") for o in lst[:3]]
        for i in ids:
            for p in (f"order/{i}", f"order/show/{i}", f"order/detail/{i}"):
                try:
                    r[p] = http("GET", f"{b}/{p}", H); break
                except urllib.error.HTTPError as e:
                    r[p] = f"HTTP {e.code}"
    except Exception as e:
        r["detalhe"] = type(e).__name__
    return r

for n, f in (("shopify", shopify), ("yever", yever)):
    try:
        out[n] = red(f()); st[n] = "ok"
    except Exception as e:
        st[n] = "falhou " + type(e).__name__
out["status"] = st
pw = os.environ["HUB_PASS"].encode()
salt, iv = os.urandom(16), os.urandom(12)
k = PBKDF2HMAC(hashes.SHA256(), 32, salt, 250000).derive(pw)
ct = AESGCM(k).encrypt(iv, json.dumps(out, ensure_ascii=False).encode(), None)
json.dump({"s": base64.b64encode(salt).decode(), "i": base64.b64encode(iv).decode(), "c": base64.b64encode(ct).decode()}, open(sys.argv[1], "w"))
print("diag:", st)
