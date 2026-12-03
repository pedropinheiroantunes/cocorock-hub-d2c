"""Coleta automática do Hub D2C (Shopify + Martz).
Lê credenciais das variáveis de ambiente (GitHub Secrets) e grava auto.json.
Não imprime dados de clientes nem valores: os logs do repositório são públicos.
"""
import json, os, sys, time, datetime as dt
import urllib.request, urllib.parse, urllib.error

API_VER = "2026-10"
OUT = sys.argv[1] if len(sys.argv) > 1 else "auto.json"
now = dt.datetime.now(dt.timezone(dt.timedelta(hours=-3)))
status = {}


def http(method, url, headers=None, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ---------------- Shopify ----------------
def shopify():
    shop = os.environ["SHOPIFY_SHOP"].strip()
    base = f"https://{shop}.myshopify.com/admin"
    form = urllib.parse.urlencode({
        "client_id": os.environ["SHOPIFY_CLIENT_ID"].strip(),
        "client_secret": os.environ["SHOPIFY_CLIENT_SECRET"].strip(),
        "grant_type": "client_credentials"}).encode()
    req = urllib.request.Request(f"{base}/oauth/access_token", data=form, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            tok = json.loads(r.read().decode())["access_token"]
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")[:200]
        raise RuntimeError(f"token {e.code}: {body}")
    H = {"X-Shopify-Access-Token": tok}
    gql = lambda q, v=None: http("POST", f"{base}/api/{API_VER}/graphql.json", H, {"query": q, "variables": v or {}})

    since = (now - dt.timedelta(days=190)).strftime("%Y-%m-%d")
    q = """query($c:String,$q:String){orders(first:50,after:$c,query:$q,sortKey:CREATED_AT){
      pageInfo{hasNextPage endCursor}
      nodes{createdAt cancelledAt displayFinancialStatus
        currentTotalPriceSet{shopMoney{amount}} currentTotalDiscountsSet{shopMoney{amount}}
        totalShippingPriceSet{shopMoney{amount}} customer{id}
        lineItems(first:25){pageInfo{hasNextPage} nodes{title variantTitle sku currentQuantity discountedUnitPriceAfterAllDiscountsSet{shopMoney{amount}}}}}}}"""
    orders, cur = [], None
    for _ in range(40):
        r = gql(q, {"c": cur, "q": f"created_at:>={since}"})
        if "errors" in r:
            raise RuntimeError("graphql orders: " + str(r["errors"])[:200])
        d = r["data"]["orders"]
        orders += d["nodes"]
        if not d["pageInfo"]["hasNextPage"]:
            break
        cur = d["pageInfo"]["endCursor"]

    months, seen_first = {}, {}
    paid = [o for o in orders if not o["cancelledAt"] and o["displayFinancialStatus"] in ("PAID", "PARTIALLY_REFUNDED", "PARTIALLY_PAID")]
    paid.sort(key=lambda o: o["createdAt"])
    for o in paid:
        m = o["createdAt"][:7]
        e = months.setdefault(m, {"mes": m, "pedidos": 0, "receita": 0.0, "clientes": set()})
        e["pedidos"] += 1
        e["receita"] += float(o["currentTotalPriceSet"]["shopMoney"]["amount"])
        e["desconto"] = e.get("desconto", 0.0) + float(o["currentTotalDiscountsSet"]["shopMoney"]["amount"])
        e["frete_cobrado"] = e.get("frete_cobrado", 0.0) + float(o["totalShippingPriceSet"]["shopMoney"]["amount"])
        e["frete_gratis"] = e.get("frete_gratis", 0) + (float(o["totalShippingPriceSet"]["shopMoney"]["amount"]) == 0)
        if o["lineItems"]["pageInfo"]["hasNextPage"]:
            status["shopify_itens"] = "pedido com mais de 25 linhas"
        it = e.setdefault("itens", {})
        for li in o["lineItems"]["nodes"]:
            k = (li["title"], li["variantTitle"] or "", li["sku"] or "")
            x = it.setdefault(k, [0, 0.0])
            x[0] += li["currentQuantity"]
            x[1] += li["currentQuantity"] * float(li["discountedUnitPriceAfterAllDiscountsSet"]["shopMoney"]["amount"])
        if o["customer"]:
            e["clientes"].add(o["customer"]["id"])
    mensal = []
    for m in sorted(months):
        e = months[m]
        mensal.append({"mes": m, "pedidos": e["pedidos"], "receita": round(e["receita"], 2), "clientes": len(e["clientes"]),
                       "desconto": round(e.get("desconto", 0), 2), "frete_cobrado": round(e.get("frete_cobrado", 0), 2), "frete_gratis": e.get("frete_gratis", 0),
                       "itens": [[*k, v[0], round(v[1], 2)] for k, v in sorted(e.get("itens", {}).items(), key=lambda z: -z[1][0]) if v[0]]})

    # últimos 7 dias, diário
    d7 = {}
    for o in paid:
        day = o["createdAt"][:10]
        if day >= (now - dt.timedelta(days=7)).strftime("%Y-%m-%d"):
            x = d7.setdefault(day, {"dia": day, "pedidos": 0, "receita": 0.0})
            x["pedidos"] += 1
            x["receita"] = round(x["receita"] + float(o["currentTotalPriceSet"]["shopMoney"]["amount"]), 2)

    out = {"mensal": mensal[-6:], "ultimos7": [d7[k] for k in sorted(d7)]}

    # sessões por semana (ShopifyQL); opcional
    try:
        sq = """query($q:String!){shopifyqlQuery(query:$q){parseErrors tableData{columns{name} rows}}}"""
        r = gql(sq, {"q": "FROM sessions SHOW sessions GROUP BY week, referrer_name SINCE -12w UNTIL today ORDER BY week ASC"})
        t = r["data"]["shopifyqlQuery"]["tableData"]
        cols = [c["name"] for c in t["columns"]]
        rows = t["rows"] if isinstance(t["rows"], list) else json.loads(t["rows"])
        wk = {}
        for row in rows:
            rec = row if isinstance(row, dict) else dict(zip(cols, row))
            w = str(rec.get("week"))[:10]
            s = int(float(rec.get("sessions") or 0))
            e = wk.setdefault(w, {"semana": w, "total": 0, "google": 0})
            e["total"] += s
            if str(rec.get("referrer_name")) == "Google":
                e["google"] += s
        # consulta própria para o Google (o filtro no WHERE é o mesmo usado no admin)
        r2 = gql(sq, {"q": "FROM sessions SHOW sessions WHERE referrer_name = 'Google' GROUP BY week SINCE -12w UNTIL today ORDER BY week ASC"})
        t2 = r2["data"]["shopifyqlQuery"]["tableData"]
        c2 = [c["name"] for c in t2["columns"]]
        rows2 = t2["rows"] if isinstance(t2["rows"], list) else json.loads(t2["rows"])
        for row in rows2:
            rec = row if isinstance(row, dict) else dict(zip(c2, row))
            w = str(rec.get("week"))[:10]
            wk.setdefault(w, {"semana": w, "total": 0, "google": 0})["google"] = int(float(rec.get("sessions") or 0))
        out["sessoes_semanais"] = [wk[k] for k in sorted(wk)]
        status["shopify_sessoes"] = "ok" if any(v["google"] for v in wk.values()) else "ok (Google sem dados)"
    except Exception as ex:
        status["shopify_sessoes"] = "falhou: " + type(ex).__name__

    # sessões por mês + decomposição LMDI da receita (sessões × conversão × ticket)
    try:
        import math
        sq = """query($q:String!){shopifyqlQuery(query:$q){parseErrors tableData{columns{name} rows}}}"""
        r = gql(sq, {"q": "FROM sessions SHOW sessions GROUP BY month SINCE -6m UNTIL today ORDER BY month ASC"})
        t = r["data"]["shopifyqlQuery"]["tableData"]
        cols = [c["name"] for c in t["columns"]]
        rows = t["rows"] if isinstance(t["rows"], list) else json.loads(t["rows"])
        sm = {}
        for row in rows:
            rec = row if isinstance(row, dict) else dict(zip(cols, row))
            sm[str(rec.get("month"))[:7]] = int(float(rec.get("sessions") or 0))
        out["sessoes_mensais"] = sm
        L = lambda a, b: (a - b) / (math.log(a) - math.log(b)) if a > 0 and b > 0 and a != b else a
        dec, mm = [], [m for m in mensal if sm.get(m["mes"]) and m["mes"] < now.strftime("%Y-%m")]
        for m0, m1 in zip(mm, mm[1:]):
            S0, S1 = sm[m0["mes"]], sm[m1["mes"]]
            C0, C1 = m0["pedidos"] / S0, m1["pedidos"] / S1
            T0, T1 = m0["receita"] / m0["pedidos"], m1["receita"] / m1["pedidos"]
            w = L(m1["receita"], m0["receita"])
            dec.append({"de": m0["mes"], "para": m1["mes"], "receita0": m0["receita"], "receita1": m1["receita"],
                        "sessoes": [S0, S1], "conversao": [round(C0 * 100, 2), round(C1 * 100, 2)], "ticket": [round(T0, 2), round(T1, 2)],
                        "efeito_sessoes": round(w * math.log(S1 / S0), 2), "efeito_conversao": round(w * math.log(C1 / C0), 2),
                        "efeito_ticket": round(w * math.log(T1 / T0), 2)})
        out["lmdi"] = dec
        r = gql(sq, {"q": "FROM sessions SHOW sessions GROUP BY day SINCE -185d UNTIL today ORDER BY day ASC"})
        t = r["data"]["shopifyqlQuery"]["tableData"]
        cols = [c["name"] for c in t["columns"]]
        rows = t["rows"] if isinstance(t["rows"], list) else json.loads(t["rows"])
        recs = [x if isinstance(x, dict) else dict(zip(cols, x)) for x in rows]
        out["sessoes_diarias"] = {str(x.get("day"))[:10]: int(float(x.get("sessions") or 0)) for x in recs}
    except Exception as ex:
        status["shopify_lmdi"] = "falhou: " + type(ex).__name__
    return out


# ---------------- Martz ----------------
def martz():
    H = {"X-API-KEY": os.environ["MARTZ_API_KEY"].strip(), "Accept": "application/json"}
    base = "https://public.martzapis.com.br/v1"

    def pages(path, params=None, limit=60):
        out, page = [], 1
        while page <= limit:
            qs = urllib.parse.urlencode({**(params or {}), "page": page, "per_page": 100})
            r = http("GET", f"{base}/{path}?{qs}", H)
            out += r.get("data", [])
            meta = r.get("meta") or {}
            if page >= int(meta.get("last_page") or 1):
                break
            page += 1
            time.sleep(0.3)
        return out

    cust = pages("customers")
    buyers = [c for c in cust if int(float(c.get("order_amount") or 0)) >= 1]
    rep = [c for c in buyers if int(float(c.get("order_amount") or 0)) >= 2]
    today = now.date()

    def days_since(c):
        d = c.get("last_order_date")
        if not d:
            return None
        try:
            return (today - dt.date.fromisoformat(d[:10])).days
        except Exception:
            return None

    ds = [days_since(c) for c in buyers]
    tot = sorted((float(c.get("order_total") or 0) / 100 for c in buyers), reverse=True)
    top10 = sum(tot[: max(1, len(tot) // 10)]) / sum(tot) if sum(tot) else 0
    seg = {
        "novos_30d": sum(1 for d in ds if d is not None and d <= 30 and True),
        "ativos_90d": sum(1 for d in ds if d is not None and d <= 90),
        "em_risco_91_180d": sum(1 for d in ds if d is not None and 90 < d <= 180),
        "inativos_180d": sum(1 for d in ds if d is not None and d > 180),
    }
    camps = pages("campaigns", limit=5)
    return {
        "clientes": len(cust),
        "compradores": len(buyers),
        "recompraram": len(rep),
        "taxa_recompra": round(len(rep) / len(buyers) * 100, 1) if buyers else 0,
        "ltv_medio": round(sum(tot) / len(tot), 2) if tot else 0,
        "top10_participacao": round(top10 * 100, 1),
        "segmentos": seg,
        "campanhas_ativas": sum(1 for c in camps if c.get("status") == "ACTIVATED"),
        "whatsapp_valido": sum(1 for c in cust if c.get("is_valid_whatsapp_number")),
    }


# ---------------- Meta (Instagram, Página, anúncios) ----------------
def meta():
    tok = os.environ.get("META_TOKEN", "").strip()
    if not tok:
        raise RuntimeError("META_TOKEN ainda não cadastrado")
    G = "https://graph.facebook.com/v23.0"
    get = lambda path, **p: http("GET", f"{G}/{path}?" + urllib.parse.urlencode({**p, "access_token": tok}))
    out = {}
    pages = get("me/accounts", fields="id,name,followers_count,fan_count,instagram_business_account").get("data", [])
    if pages:
        pg = pages[0]
        out["facebook"] = {"seguidores": pg.get("followers_count") or pg.get("fan_count")}
        ig = (pg.get("instagram_business_account") or {}).get("id")
        if ig:
            info = get(ig, fields="username,followers_count,media_count")
            out["instagram"] = {"usuario": info.get("username"), "seguidores": info.get("followers_count"), "posts": info.get("media_count")}
            try:
                since = int((now - dt.timedelta(days=28)).timestamp())
                ins = get(f"{ig}/insights", metric="reach,follower_count", period="day", since=since, until=int(now.timestamp())).get("data", [])
                for m in ins:
                    vals = [v.get("value", 0) for v in m.get("values", [])]
                    out["instagram"][m["name"] + "_28d"] = sum(vals)
            except Exception as ex:
                out["instagram"]["insights"] = "indisponível: " + type(ex).__name__
    accts = get("me/adaccounts", fields="id,name,currency").get("data", [])
    ads = []
    for a in accts[:3]:
        r = get(f"{a['id']}/insights", fields="spend,impressions,clicks,actions,action_values,purchase_roas",
                time_increment="monthly",
                time_range=json.dumps({"since": (now - dt.timedelta(days=185)).strftime("%Y-%m-%d"), "until": now.strftime("%Y-%m-%d")}))
        for row in r.get("data", []):
            acts = {x["action_type"]: float(x["value"]) for x in row.get("actions", [])}
            vals = {x["action_type"]: float(x["value"]) for x in row.get("action_values", [])}
            ads.append({"mes": row["date_start"][:7], "conta": a.get("name"),
                        "investimento": round(float(row.get("spend", 0)), 2),
                        "cliques": int(row.get("clicks", 0)),
                        "compras": int(acts.get("purchase", acts.get("offsite_conversion.fb_pixel_purchase", 0))),
                        "valor_compras": round(vals.get("purchase", vals.get("offsite_conversion.fb_pixel_purchase", 0)), 2)})
    out["anuncios_mensal"] = ads
    dia = {}
    for ac in accts[:3]:
        r = get(f"{ac['id']}/insights", fields="spend,clicks,actions,action_values", time_increment=1, limit=500,
                time_range=json.dumps({"since": (now - dt.timedelta(days=185)).strftime("%Y-%m-%d"), "until": now.strftime("%Y-%m-%d")}))
        while True:
            for row in r.get("data", []):
                ac_ = {x["action_type"]: float(x["value"]) for x in row.get("actions", [])}
                va_ = {x["action_type"]: float(x["value"]) for x in row.get("action_values", [])}
                e = dia.setdefault(row["date_start"], [0.0, 0, 0, 0.0])
                e[0] += float(row.get("spend", 0)); e[1] += int(row.get("clicks", 0))
                e[2] += int(ac_.get("purchase", ac_.get("offsite_conversion.fb_pixel_purchase", 0)))
                e[3] += va_.get("purchase", va_.get("offsite_conversion.fb_pixel_purchase", 0))
            nx = (r.get("paging") or {}).get("next")
            if not nx:
                break
            r = http("GET", nx)
    out["diario"] = {k: [round(v[0], 2), v[1], v[2], round(v[3], 2)] for k, v in sorted(dia.items())}
    return out


# ---------------- Yever (cupons e carrinhos) ----------------
def yever():
    tok = os.environ.get("YEVER_API_TOKEN", "").strip()
    if not tok:
        raise RuntimeError("YEVER_API_TOKEN ainda não cadastrado")
    H = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
    base = "https://api.yever.com.br/api/v1"
    try:
        c = http("GET", f"{base}/coupon/list", H)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"coupon/list {e.code}")
    rows = c.get("data", c if isinstance(c, list) else [])
    out = {"cupons_total": len(rows) if isinstance(rows, list) else None}
    # vendas por mês (histórico completo; a Shopify só libera os últimos 60 dias)
    ms, ds, uf, page = {}, {}, {}, 1
    while page <= 30:
        r = http("GET", f"{base}/order/list?page={page}", H)
        for o in r.get("orders", []):
            if o.get("status") != "paid":
                continue
            dd = ds.setdefault(o["created_at"][:10], {"p": 0, "r": 0.0, "f": 0.0, "g": 0, "d": 0.0, "i": {}, "u": {}})
            dd["p"] += 1
            dd["r"] += float(o.get("price_total") or 0)
            dd["f"] += float(o.get("price_shipment") or 0)
            dd["g"] += float(o.get("price_shipment") or 0) == 0
            dd["d"] += sum(float(o.get(k) or 0) for k in ("price_coupon_discount", "price_offer_discount", "price_bxgy_discount", "price_payment_discount"))
            st_uf = (o.get("shipping_address") or {}).get("province_code") or "?"
            dd["u"][st_uf] = dd["u"].get(st_uf, 0) + 1
            for pr in o.get("products", []):
                kk = (pr.get("product_title") or "") + "|" + (pr.get("variant_title") or "")
                y = dd["i"].setdefault(kk, [0, 0.0])
                y[0] += int(pr.get("quantity") or 0)
                y[1] = round(y[1] + int(pr.get("quantity") or 0) * float(pr.get("price") or 0), 2)
            e = ms.setdefault(o["created_at"][:7], {"pedidos": 0, "receita": 0.0, "frete_cobrado": 0.0, "frete_gratis": 0, "desconto": 0.0, "itens": {}})
            e["pedidos"] += 1
            e["receita"] += float(o.get("price_total") or 0)
            fr = float(o.get("price_shipment") or 0)
            e["frete_cobrado"] += fr
            e["frete_gratis"] += fr == 0
            e["desconto"] += sum(float(o.get(k) or 0) for k in ("price_coupon_discount", "price_offer_discount", "price_bxgy_discount", "price_payment_discount"))
            for pr in o.get("products", []):
                x = e["itens"].setdefault((pr.get("product_title") or "", pr.get("variant_title") or "", ""), [0, 0.0])
                x[0] += int(pr.get("quantity") or 0)
                x[1] += int(pr.get("quantity") or 0) * float(pr.get("price") or 0)
        if page >= int((r.get("paginate") or {}).get("last") or 1):
            break
        page += 1
    out["diario"] = {k: {**v, "r": round(v["r"], 2), "f": round(v["f"], 2), "d": round(v["d"], 2)} for k, v in sorted(ds.items())}
    out["mensal"] = [{"mes": m, **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in e.items() if k != "itens"},
                      "itens": [[*k, v[0], round(v[1], 2)] for k, v in sorted(e["itens"].items(), key=lambda z: -z[1][0]) if v[0]]} for m, e in sorted(ms.items())]
    # cupons únicos criados pelo robô (prefixo CROCK-)
    if isinstance(rows, list):
        mine = [r for r in rows if str(r.get("code", "")).startswith("CROCK-")]
        out["cupons_unicos"] = len(mine)
        out["cupons_unicos_usados"] = sum(1 for r in mine if (r.get("used") or r.get("quantity_used") or 0))
    # formato do link de recuperação de carrinho (sem dados pessoais)
    try:
        import re
        cr = http("GET", f"{base}/cart/list", H)
        carts = cr.get("data", cr if isinstance(cr, list) else [])
        if carts:
            c0 = carts[0]
            out["campos_carrinho"] = sorted(list(c0.keys()))[:40]
            links = [str(v) for k, v in c0.items() if isinstance(v, str) and v.startswith("http")]
            out["padrao_links_carrinho"] = [re.sub(r"([/=?&])[A-Za-z0-9_\-]{6,}", r"\1<id>", l) for l in links][:5]
    except Exception as ex:
        out["padrao_links_carrinho"] = "falhou: " + type(ex).__name__
    return out



auto = {"gerado_em": now.isoformat(timespec="minutes")}
for name, fn in (("shopify", shopify), ("martz", martz), ("meta", meta), ("yever", yever)):
    try:
        auto[name] = fn()
        status[name] = "ok"
    except Exception as ex:
        status[name] = "falhou: " + type(ex).__name__ + " " + str(ex)[:120].replace(os.environ.get("MARTZ_API_KEY", "§"), "***")
auto["status"] = status
json.dump(auto, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
print("status:", json.dumps(status, ensure_ascii=False))
