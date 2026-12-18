"""Prioritize demonstrated demand and value before social signals."""
import math
from urllib.parse import urlsplit


def value(p,k):
    try:
        x=float(p.get(k) or 0)
        return x if math.isfinite(x) else 0
    except (TypeError,ValueError):
        return 0


def qualified(p):
    from fetch_shopee_products import is_eligible_product
    return (is_eligible_product(p) and value(p,"price_min")>0
            and 0<value(p,"commission_rate")<=1 and value(p,"sales")>=10
            and 4.5<=value(p,"rating")<=5 and str(p.get("item_id","")).isdigit()
            and str(p.get("affiliate_url","")).startswith("https://")
            and str(p.get("image_url","")).startswith("https://"))


def score(p):
    price=value(p,"price_min")
    high=value(p,"price_max") or price
    rate=value(p,"commission_rate")
    sales=value(p,"sales")
    rating=value(p,"rating")
    # Editorial weights, not a prediction of sales or guaranteed payout.
    demand=min(36,10*math.log10(1+sales))
    trust=22*(rating-4.5)/.5
    ticket=15 if 15<=price<=150 else 7 if price<=250 else 0
    spread=10 if high>price*3 else 0
    reward=min(14,5*math.log1p(max(0,price*rate)))
    trend=4 if p.get("trending_topic") or p.get("viral_reference") else 0
    return round(demand+trust+ticket+reward+trend-spread,3)


def ranked(products):
    return sorted(filter(qualified,products),key=score,reverse=True)


def evidence(product):
    return (f"Na consulta à Shopee, o anúncio tinha {int(value(product,'sales'))} vendas "
            f"e nota {value(product,'rating'):.1f} de 5.").replace(".",",",1)


def site_offer(product,app,secret):
    from fetch_shopee_products import generate_tracking_link
    origin=str(product.get("product_url") or "")
    item=str(product.get("item_id") or "")
    host=urlsplit(origin).hostname or ""
    if not (app and secret and item.isdigit() and origin.startswith("https://")
            and (host=="shopee.com.br" or host.endswith(".shopee.com.br"))):
        return product
    link=generate_tracking_link(origin,["codigo","item"+item],app,secret)
    if link.startswith("https://s.shopee.com.br/"):
        print(f"SITE_TRACKING_OK: codigo item{item}")
        return dict(product,affiliate_url=link)
    print("SITE_TRACKING_FALLBACK: mantendo link original de afiliado")
    return product
