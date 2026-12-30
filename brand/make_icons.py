import math
from PIL import Image, ImageDraw, ImageFont, ImageFilter
S=2048; OUT=1024
BG=(24,14,16); RED=(214,38,38); DEEP=(120,16,22); BONE=(240,230,210); HOT=(255,126,40)

def skull(d,cx,cy,w,bone=BONE,hole=BG):
    h=w*1.0
    d.ellipse([cx-w/2,cy-h*.55,cx+w/2,cy+h*.28],fill=bone)
    jw=w*.58
    d.rounded_rectangle([cx-jw/2,cy+h*.1,cx+jw/2,cy+h*.5],radius=w*.05,fill=bone)
    er=w*.135
    for sx in(-1,1):
        ex=cx+sx*w*.2; ey=cy-h*.06
        d.ellipse([ex-er,ey-er*1.1,ex+er,ey+er*1.1],fill=hole)
    n=w*.065
    d.polygon([(cx,cy+h*.09),(cx-n,cy+h*.21),(cx+n,cy+h*.21)],fill=hole)
    for i in(-1,0,1):
        x=cx+i*jw*.25
        d.line([(x,cy+h*.3),(x,cy+h*.5)],fill=hole,width=int(w*.035))

def base(bg=BG):
    return Image.new('RGB',(S,S),bg)

def turbine():
    im=base(); d=ImageDraw.Draw(im); c=S/2
    d.ellipse([c-930,c-930,c+930,c+930],fill=DEEP)
    d.ellipse([c-860,c-860,c+860,c+860],fill=BG)
    n=11
    for i in range(n):
        a=2*math.pi*i/n
        pts=[]
        for t in[x/20 for x in range(21)]:
            r=380+450*t; th=a+0.95*t
            pts.append((c+r*math.cos(th),c+r*math.sin(th)))
        for t in[x/20 for x in range(20,-1,-1)]:
            r=380+450*t; th=a+0.95*t+0.30-0.12*t
            pts.append((c+r*math.cos(th),c+r*math.sin(th)))
        d.polygon(pts,fill=RED)
    d.ellipse([c-420,c-420,c+420,c+420],fill=BG)
    skull(d,c,c-10,560)
    return im

def speed():
    im=base(RED); d=ImageDraw.Draw(im); c=S/2
    for y,x0,x1,w in[(620,120,760,70),(800,40,700,90),(1000,0,640,110),(1200,60,700,90),(1390,160,780,70)]:
        d.rounded_rectangle([x0,y-w/2,x1,y+w/2],radius=w/2,fill=BG)
    skull(d,c+210,c-30,1050,bone=BONE,hole=RED)
    return im

def mono():
    im=base(BG); d=ImageDraw.Draw(im); c=S/2
    for i in range(7):
        x=-300+i*420
        d.polygon([(x,S),(x+200,S),(x+900,0),(x+700,0)],fill=(40,20,22))
    f=ImageFont.truetype('/System/Library/Fonts/Supplemental/Impact.ttf',1180)
    t='ТА'
    b=d.textbbox((0,0),t,font=f)
    x=c-(b[2]-b[0])/2-b[0]; y=c-(b[3]-b[1])/2-b[1]
    d.text((x+36,y+36),t,font=f,fill=DEEP)
    d.text((x,y),t,font=f,fill=RED)
    return im

ims={'turbine':turbine(),'speed':speed(),'mono':mono()}
sheet=Image.new('RGB',(1500,720),(240,240,240))
for i,(n,im) in enumerate(ims.items()):
    im=im.resize((OUT,OUT),Image.LANCZOS); im.save(f'icon-{n}.png')
    mask=Image.new('L',(460,460),0); ImageDraw.Draw(mask).ellipse([0,0,459,459],fill=255)
    sheet.paste(im.resize((460,460),Image.LANCZOS),(20+i*490,20),mask)
    m2=Image.new('L',(96,96),0); ImageDraw.Draw(m2).ellipse([0,0,95,95],fill=255)
    sheet.paste(im.resize((96,96),Image.LANCZOS),(200+i*490,520),m2)
sheet.save('sheet.png')
