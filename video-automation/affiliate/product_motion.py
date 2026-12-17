"""Original illustrative sequences plus item-specific, cleared demo footage."""
from pathlib import Path
from functools import lru_cache
import math
import re
import subprocess
import unicodedata
from PIL import Image, ImageDraw, ImageFont, ImageOps

# Only reviewed files committed by the channel with permission for all three networks.
def footage(item):
    if not re.fullmatch(r"\d+",str(item)):
        return None
    folder=Path(__file__).parent/"approved_demos"
    path=folder/f"{item}.mp4"
    proof=folder/f"{item}.license.txt"
    if path.is_file() and proof.is_file() and proof.read_text(encoding="utf8").strip():
        return path


def kind(name):
    s=unicodedata.normalize("NFKD",name.lower()).encode("ascii","ignore").decode()
    if re.search(r"\b(refil|reposicao|pecas?|capas?|filtro|lamina|acessorios?|adaptador|resistencia)\b",s):
        return "detail"
    if re.search(r"\bbone\b",s) and "snapback" in s:
        return "snap"
    for pattern,k in [
        ("robo aspirador|aspirador robo","robot"),("mop|rodo","mop"),
        ("liquidificador|mixer|triturador|processador de alimentos","blend"),
        ("ventilador","fan"),("organizador de gaveta|colmeia organizadora","drawer"),
        ("power bank|powerbank|carregador portatil","battery"),
        ("suporte (?:para |de )?(?:celular|smartphone)","stand"),
        ("luminaria|abajur","lamp"),("fone de ouvido|fones de ouvido|headphone","sound"),
        ("seladora de embalagens|mini seladora","seal"),
        ("repetidor (?:de )?(?:sinal|wi.?fi)","wifi"),
        ("escova secadora|secador de cabelo","dryer"),
    ]:
        if re.search(r"\b(?:"+pattern+r")\b",s):
            return k
    return "detail"


TITLES={
    "robot":"Limpeza do piso","mop":"Passe pelo piso","blend":"Preparo dos alimentos",
    "fan":"Circulação de ar","drawer":"Cada peça no lugar","battery":"Recarga do celular",
    "stand":"Apoie o celular","lamp":"Iluminação do ambiente","sound":"Ouça sua playlist",
    "seal":"Fechamento da embalagem","wifi":"Repetição do sinal","dryer":"Fluxo de ar",
    "snap":"Ajuste o fecho traseiro",
    "detail":"Veja de perto",
}
ink="#15213B"
accent="#FF682E"
teal="#00867A"

@lru_cache(48)
def font(size):
    return ImageFont.truetype("DejaVuSans-Bold.ttf",size)

def diagram(k,t,photo):
    im=Image.new("RGB",(620,420),"#FFF4DE")
    d=ImageDraw.Draw(im)
    p=.5-.5*math.cos(math.pi*t)
    def rect(x,y,w,h,c,r=16):
        d.rounded_rectangle((x,y,x+w,y+h),r,c)
    def dot(x,y,r,c):
        d.ellipse((x-r,y-r,x+r,y+r),c)
    def line(a,b,c=ink,w=12):
        d.line((a,b),c,w)
    if k=="snap":
        # Rear view of a generic snapback. The two strips overlap, then snap together.
        d.pieslice((69,35,551,545),180,360,teal)
        d.pieslice((167,151,453,429),180,360,"#FFF4DE")
        dot(310,37,13,ink)
        line((310,46),(310,137),ink,5)
        rect(69,279,111,71,teal)
        rect(440,279,111,71,teal)
        rect(143,293,214,47,ink)
        for j in range(5):
            dot(199+j*34,316,10,"white")
        x=321-round(67*min(1,p*1.4))
        y=221+round(72*max(0,(p-.68)/.32))
        d.polygon([(x+130,y),(469,293),(469,340),(x+130,y+47)],accent)
        rect(x,y,152,47,accent)
        for j in range(4):
            dot(x+13+j*34,y+23,9,"white" if p>.98 else ink)
        if p>.98:
            line((296,368),(310,382),teal,8)
            line((310,382),(347,355),teal,8)
    elif k in ("robot","mop"):
        for y in range(100,410,84):
            line((0,y),(620,y),"#E5D5BB",4)
        x=75+p*456
        for j in range(21):
            a=94+j*21
            if a>x:
                dot(a,250+39*math.sin(j*9),6,"#976448")
        if k=="robot":
            dot(x,250,77,ink)
            dot(x,250,61,"white")
            dot(x,220,18,teal)
        else:
            line((x,250),(x+68,36),ink,21)
            rect(x-65,222,130,64,teal)
            rect(x-65,267,130,30,ink)
    elif k=="blend":
        rect(161,60,298,250,ink,44)
        rect(177,78,266,213,"#CDFAEF",34)
        for j in range(32):
            a=j*2.4+14*t
            dot(310+(99-j%4*10)*math.sin(a),205+(57-j%5*5)*math.cos(a*1.5),19-13*p,[accent,teal,"#E94365"][j%3])
        rect(200,292,220,85,ink)
        dot(310,337,21,accent)
    elif k in ("fan","dryer"):
        if k=="dryer":
            rect(107,195,59,193,ink)
            rect(34,118,215,155,teal,48)
            rect(201,144,98,104,ink)
            for j in range(5):
                x=315+((t*490+j*74)%202)
                line((x,156+j*20),(x+78,156+j*20),teal,8)
            return im
        dot(168,207,140,ink)
        dot(168,207,126,"white")
        for j in range(4):
            a=j*math.pi/2+t*13
            line((168,207),(168+102*math.cos(a),207+102*math.sin(a)),teal,43)
        dot(168,207,32,accent)
        for j in range(6):
            x=315+((t*490+j*74)%202)
            line((x,99+j*42),(x+78,99+j*42),teal,9)
    elif k=="drawer":
        rect(48,68,524,310,ink)
        for j in range(6):
            x,y=64+j%3*166,83+j//3*146
            rect(x,y,157,136,"white")
            u=max(0,min(1,t*2.8-j*.32))
            rect(x+20,y+22-310*(1-u),115,93,[teal,accent,"#E95882"][j%3])
    elif k in ("battery","stand"):
        if k=="stand":
            rect(136,340,348,34,ink)
            rect(282,217,56,140,ink)
        x=222 if k=="stand" else 368
        y=38-int(157*(1-p)) if k=="stand" else 64
        rect(x,y,176,292,ink,30)
        rect(x+12,y+16,152,254,"white")
        if k=="stand":
            rect(200,298,220,41,teal)
        else:
            rect(55,101,151,218,teal)
            line((206,210),(368,210))
            dot(206+p*151,210,15,accent)
            rect(x+35,102,106,180,ink)
            h=20+int(108*p)
            rect(x+45,272-h,86,h,teal,7)
    elif k=="lamp":
        d.polygon([(233,173),(387,173),(586,382),(34,382)],(255,243-int(32*p),222-int(144*p)))
        line((310,0),(310,77))
        d.polygon([(262,65),(358,65),(412,175),(208,175)],ink)
        line((66,383),(554,383),ink,17)
    elif k=="seal":
        rect(140,80,340,291,teal)
        x=140+340*p
        line((140,129),(x,129),"white",14)
        rect(x-57,76,114,85,ink)
        dot(x,117,17,accent)
    elif k=="wifi":
        for x,delay in [(133,0),(401,.34)]:
            rect(x-79,294,158,57,ink)
            if t>=delay:
                for i in range(3):
                    r=35+((t-delay)*260+i*54)%162
                    d.arc((x-r,287-r,x+r,287+r),226,314,teal,11)
    elif k=="sound":
        d.arc((127,42,493,406),180,360,ink,34)
        for x in [108,447]:
            rect(x,193,66,135,ink)
        for i in range(11):
            h=16+66*abs(math.sin(16*t+i*.68))
            rect(193+22*i,247-h,13,h*2,teal,6)
    else:
        im=ImageOps.fit(photo,(620,420),Image.Resampling.LANCZOS)
        x=int(117+386*p)
        lens=im.crop((x-58,152,x+58,268)).resize((212,212),Image.Resampling.LANCZOS)
        mask=Image.new("L",lens.size)
        ImageDraw.Draw(mask).ellipse((0,0,211,211),255)
        im.paste(lens,(x-106,104),mask)
        ImageDraw.Draw(im).ellipse((x-106,104,x+106,316),outline=accent,width=9)
    return im


def make_insert(name,photo,item,folder,vertical):
    source=footage(item)
    if source:
        return source,"footage"
    k=kind(name)
    path=folder/("focus-vertical.mp4" if vertical else "focus-wide.mp4")
    size=(720,1280) if vertical else (1280,720)
    bg=Image.new("RGB",size,ink)
    draw=ImageDraw.Draw(bg)
    def title(cx,y,text,sz,w,color):
        while draw.textlength(text,font=font(sz))>w and sz>16:
            sz-=2
        draw.text((cx,y),text,font=font(sz),anchor="mm",fill=color)
    with Image.open(photo) as img:
        product=img.convert("RGB")
    if vertical:
        center,top,xy,box=350,490,(52,218),(596,252)
    else:
        center,top,xy,box=917,144,(38,70),(528,507)
    draw.rounded_rectangle((*xy,xy[0]+box[0],xy[1]+box[1]),28,"white")
    fit=ImageOps.contain(product,box,Image.Resampling.LANCZOS)
    bg.paste(fit,(xy[0]+(box[0]-fit.width)//2,xy[1]+(box[1]-fit.height)//2))
    title(center,top+425,TITLES[k],41,573,"white")
    title(center,180 if vertical else top+477,"USO ILUSTRATIVO" if k!="detail" else "DETALHE DA FOTO",25,573,"#FFC763")
    cmd=["ffmpeg","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24","-s",f"{size[0]}x{size[1]}",
         "-r","24","-i","-","-an","-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p",str(path)]
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    try:
        for i in range(72):
            frame=bg.copy()
            frame.paste(diagram(k,i/71,product).resize((568,386)),(center-284,top))
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        result=proc.wait()
    if result:
        raise RuntimeError("Falha na animação de uso")
    return path,k
