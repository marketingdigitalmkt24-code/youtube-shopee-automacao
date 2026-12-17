"""Product-first animated edit using only official gallery photos."""
import math
import re
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps, ImageFilter
from product_motion import font, kind, diagram, footage, TITLES


def prompts(name):
    for pattern,lines in [
        (r"caf[eé]|m[oó]vel|arm[aá]rio|prateleira|estante|gaveta|organizador|mesa\b|sof[aá]",
         ("Cabe no seu espaço?", "Meça a largura disponível", "Compare a profundidade", "Confira o que vem no kit")),
        (r"camis|calça|vestido|blusa|shorts|roupa|bon[eé]\b|jaqueta",
         ("Qual tamanho escolher?", "Compare suas medidas", "Confira o tecido", "Veja fotos de compradores")),
        (r"tênis|sapato|sandália|chinelo|bota\b",
         ("Qual é o seu número?", "Meça o pé em centímetros", "Compare com a tabela", "Veja as cores disponíveis")),
        (r"fone|usb|celular|smartphone|carregador|tablet|bluetooth|cabo\b",
         ("Funciona no seu aparelho?", "Compare os modelos", "Confira a conexão", "Veja os itens inclusos")),
        (r"ventilador|secador|aspirador|liquidificador|elétric|air fryer",
         ("Qual versão escolher?", "Confira a voltagem", "Compare a potência", "Veja os acessórios")),
        (r"panela|frigideira|cozinha|forma\b|garrafa|pote\b|copo\b",
         ("Qual tamanho vale a pena?", "Confira a capacidade", "Compare os materiais", "Veja as medidas do anúncio")),
    ]:
        if re.search(pattern,name.lower()):
            return lines
    return ("O que conferir antes de comprar?", "Veja a versão selecionada",
            "Confira o que acompanha", "Compare fotos de compradores")


def showcase(name, photos, folder, duration, vertical, platform, item, cta, display):
    w,h=(720,1280) if vertical else (1280,720)
    path=folder/"showcase.mp4"
    source=footage(item)
    mode="footage" if source else kind(name)
    colors=[("#351827","#FF754B"),("#092F35","#4CE1BD"),("#201B46","#FFBC54")]
    base,accent=colors[sum(name.encode())%len(colors)]
    bg=Image.new("RGB",(w,h),base)
    glow=ImageDraw.Draw(bg)
    glow.ellipse((-w//2,-h//2,w,h*2//3),accent)
    bg=bg.filter(ImageFilter.GaussianBlur(w//3))
    pics=[]
    seen=set()
    side=598 if vertical else 558
    for file in photos[:8]:
        with Image.open(file) as src:
            photo=ImageOps.exif_transpose(src).convert("RGB")
        sig=photo.resize((12,12)).tobytes()
        if any(sum(abs(a-b) for a,b in zip(sig,old))<len(sig)*6 for old in seen):
            continue
        seen.add(sig)
        pics.append(ImageOps.contain(photo,(side,side),Image.Resampling.LANCZOS))
    if not pics:
        raise ValueError("Sem imagem oficial")
    lines=prompts(name)
    total=math.ceil(duration*24)
    frames=[]
    end=max(.65,1-(3.5 if vertical else 6)/duration)
    for i in range(4):
        frames.append((lines[i],["ANTES DE COMPRAR","01   /   03","02   /   03","03   /   03"][i]))
    frames.append((cta,"ONDE ENCONTRAR"))
    cmd=["ffmpeg","-y","-v","error","-f","rawvideo","-pix_fmt","rgb24","-s",f"{w}x{h}","-r","24",
         "-i","-","-an","-c:v","libx264","-preset","veryfast","-crf","17","-pix_fmt","yuv420p",str(path)]
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    try:
        for index in range(total):
            t=index/total
            stage=min(4,int(4*t/end))
            local=(t-stage*end/4)/(end/4 if stage<4 else 1-end)
            frame=bg.copy()
            draw=ImageDraw.Draw(frame)
            headline,tag=frames[stage]
            def text(x,y,copy,size,color,width):
                while size>16 and draw.textlength(copy,font=font(size))>width:
                    size-=1
                draw.text((x,y),copy,anchor="mm",fill=color,font=font(size))
            # The code and subtitles are composited later in their own safe areas.
            cx=346 if vertical else 329
            cy=521 if vertical else 316
            pct=min(.999,t/end)*min(len(pics),max(1,int(duration*end/1.6)))
            pic=pics[int(pct)]
            shift=int(42*math.sin(math.pi*2*t)) if not vertical else int(15*math.sin(math.pi*2*t))
            cx+=shift
            cy+=int(12*math.cos(math.pi*4*t))
            scale=.92+.06*math.sin(t*math.pi*3)+.035*min(1,t*10)
            if len(pics)>1 and int(pct)>0:
                cx+=int(190*max(0,1-(pct-int(pct))*8)**2)
            # Move the entire photo to make room for the animated buying guide.
            guide=mode=="detail" and stage in (1,2,3)
            reveal=min(1,local*5,(1-local)*5) if guide else 0
            scale-=.19*reveal
            cy-=int(50*reveal)
            edge=int(side*scale)
            x,y=cx-edge//2,cy-edge//2
            draw.rounded_rectangle((x+7,y+10,x+edge+7,y+edge+10),28,base)
            draw.rounded_rectangle((x-6,y-6,x+edge+6,y+edge+6),27,"white")
            fitted=pic.resize((int(pic.width*scale),int(pic.height*scale)),Image.Resampling.BILINEAR)
            frame.paste(fitted,(cx-fitted.width//2,cy-fitted.height//2))
            if guide:
                top=746 if vertical else 510
                full=460
                left=(346 if vertical else 330)-full//2
                progress=min(1,local*1.6)
                yy=top+int(80*(1-reveal))
                if reveal>.2:
                    draw.rounded_rectangle((left-14,yy-10,left+full+14,yy+72),20,base)
                    if "Meça" in headline or "profundidade" in headline or "medidas" in headline:
                        length=max(3,int(progress*full))
                        draw.rounded_rectangle((left,yy,left+length,yy+60),8,accent)
                        for j in range(1,length//12):
                            xp=left+j*12
                            draw.line((xp,yy,xp,yy+(34 if j%5==0 else 15)),base,3)
                    else:
                        for j in range(3):
                            xp=left+14+152*j
                            active=progress*3>j
                            color=accent if active else "#80889B"
                            draw.ellipse((xp,yy+6,xp+48,yy+54),fill=color)
                            draw.line((xp+61,yy+30,xp+121,yy+30),color,7)
                            if active:
                                draw.line([(xp+10,yy+28),(xp+21,yy+38),(xp+38,yy+17)],base,5)
            tx=345 if vertical else 945
            ty=862 if vertical else 203
            text(tx,ty," ".join(display.split()[:6]).upper(),29,"white",586)
            slide=int(28*max(0,1-local*6)**2)
            label_y=931 if vertical else 299
            draw.rounded_rectangle((tx-158,label_y-24,tx+158,label_y+24),24,accent)
            text(tx,label_y,tag,21,base,296)
            if vertical:
                text(tx,1013+slide,headline,46,"white",600)
            else:
                words=headline.split()
                cut=min(range(1,len(words)),key=lambda j:abs(len(" ".join(words[:j]))-len(" ".join(words[j:]))),default=1)
                for j,line in enumerate((" ".join(words[:cut])," ".join(words[cut:]))):
                    text(tx,385+j*64+slide,line,55,"white",554)
            if mode not in ("detail","footage") and stage==1:
                demo=diagram(mode,local,pic).resize((edge,round(edge*.68)))
                frame.paste(demo,(x,cy-demo.height//2))
                text(cx,cy-demo.height//2-37,"USO ILUSTRATIVO",22,base,edge-25)
                text(cx,cy+demo.height//2+37,TITLES[mode],27,base,edge-20)
            bar=1088 if vertical else 551
            draw.rounded_rectangle((tx-236,bar,tx+236,bar+7),3,"#697186")
            draw.rounded_rectangle((tx-236,bar,tx-235+int(471*t),bar+7),3,accent)
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Erro ao montar vitrine")
    return path,mode,source
