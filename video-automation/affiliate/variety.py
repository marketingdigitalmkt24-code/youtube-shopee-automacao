"""Cross-channel product families and positive title evidence for carousel themes."""
import hashlib
import re
import unicodedata
from datetime import date, timedelta


def norm(title):
    return " ".join(re.findall("[a-z0-9]+",unicodedata.normalize("NFKD",title.casefold()).encode("ascii","ignore").decode()))


# Each pattern identifies a family, not a seller, SKU, colour or pack size.
GROUPS = {
    "informática": [
        r"teclados?|keyboards?|keycaps?",r"mouse ?pads?",r"mouses?|trackball",r"notebooks?|laptops?|macbook",
        r"monitores?|monitor",r"webcams?",r"ssd|disco rigido",r"memoria ram",r"gabinete gamer",r"placa de video",
        r"processador (?:intel|amd|ryzen)",r"hub usb",r"impressora",r"roteador|repetidor wifi"],
    "pet":[r"racao",r"coleiras?",r"bebedouro pet",r"arranhador",r"comedouro",r"tapete higienico"],
    "beleza":[r"escova.{0,25}(?:alis|secad|modelad)\w*|alisador\w*|chapinha|prancha de cabelo",
        r"secador de cabelo",r"batons?|batom|gloss|lip tint",r"base (?:de maquiagem|facial|liquida para rosto)",
        r"rimel|mascara de cilios",r"pinceis de maquiagem|pincel de maquiagem",r"perfume|colonia|body splash",
        r"shampoo|xampu",r"condicionador",r"hidratante|creme facial|creme corporal",r"serum|retinol",
        r"protetor solar",r"esmaltes?",r"blush",r"delineador",r"paleta de sombras",r"corretivo facial"],
    "casa e decoração":[r"cantinho (?:do |de )?cafe|cantinho cafe|canto do cafe",r"almofadas?",r"cortinas?",
        r"tapetes?",r"espelhos?",r"quadros?",r"abajur|luminarias?",r"vasos?",r"adesivo de parede",
        r"papel de parede",r"relogio de parede",r"placa decorativa",r"lencol|lencois",r"edredom"],
    "cozinha":[r"espetos?|rotisserie|gira grill|giragrill",r"panela[s]?",r"frigideiras?",r"potes?",r"talheres|talher",
        r"liquidificador",r"cafeteira",r"air ?fryer|fritadeira",r"chaleira",r"processador de alimentos|triturador",
        r"garrafa termica",r"copos?",r"canecas?",r"pratos?",r"escorredor",r"assadeiras?",r"facas?"],
    "organização":[r"cabides?",r"colmeias?",r"sapateiras?",r"prateleiras?",r"nichos?",r"caixa organizadora",r"organizador de gaveta"],
    "ferramentas":[r"furadeira|parafusadeira",r"brocas?",r"serra eletrica",r"martelete",r"trena",r"lixadeira",r"martelo",r"kit de ferramentas"],
    "moda":[r"vestidos?",r"camisetas?",r"calcas?",r"tenis",r"bolsas?",r"blusas?",r"pijamas?",r"botas?",r"chinelos?",r"jaquetas?",r"sutia",r"bones?"],
    "esportes e lazer":[r"extensores?|extensor|elastico.{0,15}(?:fitness|pedal|academia)|faixa elastica",r"halteres?",r"colchonete",r"bicicleta",r"corda de pular"],
    "eletrônicos":[r"fone[s]? (?:de ouvido|bluetooth)|headset",r"carregador|power ?bank",r"caixa de som",r"microfone",r"smartwatch",r"projetor",r"ventilador",r"camera de seguranca"],
}
PATTERNS=[(category,pattern,re.compile(r"\b(?:"+pattern+r")\b")) for category,patterns in GROUPS.items() for pattern in patterns]


def identify(name):
    title=norm(name)
    matches=[(cat,pattern) for cat,pattern,rx in PATTERNS if rx.search(title)]
    if re.search(r"\bespetos?\b|\brotisserie\b|\bgira ?grill\b",title):
        return "cozinha","espeto"
    if matches:
        cat,key=matches[0]
        if cat=="informática":
            return cat,key
        if "cantinho" in title and "cafe" in title:
            return "casa e decoração","cantinho-cafe"
        if cat=="beleza" and re.search(r"\b(gamer|computador|pc|usb|hardware|informatica|pet|automotivo)\b",title):
            cat=""
        return cat,key
    words=[w for w in title.split() if len(w)>2 and w.isalpha() and w not in
           "kit com para sem premium novo nova oferta original mini preto preta branco branca frete gratis promocao pecas unidades jogo super".split()]
    return "", " ".join(sorted(words[:4])) or title


def key(name):
    return hashlib.sha256(identify(name)[1].encode()).hexdigest()[:24]


def recent(day):
    from video_common import find_monthly_release,list_release_assets
    today=date.fromisoformat(day)
    seen=set()
    # Confirmed posts from before family markers were introduced.
    if date(2026,12,17)<=today<date(2027,1,16):
        seen.update(key(x) for x in ("Espeto giratório","Cantinho do café","Escova alisadora","Extensor com pedal","Base teclado gamer"))
    for month in {(today-timedelta(days=n)).strftime("%Y-%m-01") for n in range(30)}:
        repo,session,release=find_monthly_release("shopee",month,create=False)
        if not release:
            continue
        for asset in list_release_assets(session,repo,release):
            match=re.fullmatch(r"family-([a-f0-9]{24})\.json",asset["name"])
            if match and asset.get("created_at","")[:10]>=(today-timedelta(days=29)).isoformat():
                seen.add(match[1])
    return seen


def reserve(day,names):
    from video_common import upload_release_marker
    keys={key(n) for n in names}
    if len(keys)!=len(names) or keys & recent(day):
        raise RuntimeError("Família já usada, cancelando antes da publicação")
    for family in sorted(keys):
        if not upload_release_marker("shopee",day,f"family-{family}.json",{"date":day,"family":family}):
            raise RuntimeError("Outro horário já reservou esta família")


def themed(products,seen,used,count):
    groups={}
    for p in products:
        item=str(p.get("item_id",""))
        cat,_=identify(p.get("name",""))
        family=key(p.get("name",""))
        if not cat or not item.isdigit() or item in used or family in seen:
            continue
        if not all(str(p.get(field,"")).startswith("https://") for field in ("image_url","affiliate_url")):
            continue
        group=groups.setdefault(cat,{})
        if any(x["image_url"]==p["image_url"] or x["item_id"]==p["item_id"] for x in group.values()):
            continue
        group.setdefault(family,dict(p,keyword=cat))
        if len(group)>=count:
            return list(group.values())
    best=max(groups.values(),key=len,default={})
    return list(best.values()) if len(best)>=3 else []
