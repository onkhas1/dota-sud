import math,random
from PIL import Image, ImageDraw
S=1024
INK=(20,20,20)

def blob(cx,cy,rx,ry,seed,n=40,w=.035):
    random.seed(seed); pts=[]
    for i in range(n):
        a=2*math.pi*i/n; k=1+random.uniform(-w,w)
        pts.append((cx+rx*k*math.cos(a),cy+ry*k*math.sin(a)))
    return pts

def shape(d,pts,fill,width=12):
    d.polygon(pts,fill=fill)
    d.line(pts+[pts[0]],fill=INK,width=width,joint='curve')

def scrib(d,pts,width=10,fill=INK,seed=1):
    random.seed(seed)
    d.line([(x+random.uniform(-5,5),y+random.uniform(-5,5)) for x,y in pts],fill=fill,width=width,joint='curve')

def chart(d):
    # кривой падающий график за спиной
    scrib(d,[(70,210),(220,140),(310,300),(450,250),(600,420),(720,330),(900,600)],22,(220,30,30),3)
    d.polygon([(900,640),(850,540),(950,560)],fill=(220,30,30))

def gabe():
    im=Image.new('RGB',(S,S),(255,226,70)); d=ImageDraw.Draw(im)
    chart(d)
    # плечи
    shape(d,[(110,1024),(170,830),(350,760),(680,760),(860,840),(925,1024)],(30,30,34))
    # голова
    shape(d,blob(512,470,265,315,7),(240,190,155))
    # лысина и остатки волос
    for sx in(-1,1):
        shape(d,blob(512+sx*240,330,50,95,11+sx),(150,140,130),8)
    # борода
    beard=[(245,500),(290,480),(345,590),(430,610),(512,590),(600,610),(680,590),(735,480),(780,500),(770,690),(690,810),(590,860),(512,870),(430,860),(335,810),(255,690)]
    shape(d,beard,(205,200,195))
    random.seed(4)
    for _ in range(45):
        x=random.randint(290,735); y=random.randint(640,840)
        d.line([(x,y),(x+random.randint(-14,14),y+28)],fill=(120,115,110),width=6)
    # рот
    shape(d,[(415,675),(610,665),(590,735),(512,760),(435,735)],(250,250,245),9)
    scrib(d,[(425,700),(600,695)],6,INK,8)
    # нос
    scrib(d,[(515,455),(480,575),(545,585)],10,INK,5)
    # очки
    for cx in(385,640):
        d.rounded_rectangle([cx-88,395,cx+88,490],radius=22,fill=(255,255,255),outline=INK,width=11)
    scrib(d,[(473,435),(552,435)],10,INK,9)
    # разные глаза, чтобы было всрато
    d.ellipse([360,420,400,465],fill=INK); d.ellipse([650,430,682,462],fill=INK)
    # брови
    scrib(d,[(300,365),(380,345),(460,375)],14,INK,10); scrib(d,[(570,380),(650,340),(725,355)],14,INK,11)
    return im

def pudge():
    im=Image.new('RGB',(S,S),(120,200,235)); d=ImageDraw.Draw(im)
    chart(d)
    # туша
    shape(d,blob(512,800,420,380,21),(150,175,120))
    # голова
    shape(d,blob(512,450,260,250,22),(165,185,130))
    # шов на пузе
    scrib(d,[(512,720),(500,800),(525,880),(505,980)],12,(120,30,30),6)
    for y in(750,810,870,930):
        d.line([(470,y),(545,y+8)],fill=(120,30,30),width=9)
    # глаза
    d.ellipse([370,350,470,450],fill=(255,255,255),outline=INK,width=10)
    d.ellipse([570,375,640,445],fill=(255,255,255),outline=INK,width=10)
    d.ellipse([410,395,445,430],fill=INK); d.ellipse([590,400,615,425],fill=INK)
    # пасть с зубами
    shape(d,[(340,520),(690,505),(650,620),(380,630)],(120,25,35),11)
    for x,up in[(390,1),(460,1),(530,1),(610,1),(430,0),(560,0)]:
        y=515 if up else 628
        d.polygon([(x-22,y),(x+22,y),(x,y+(58 if up else -48))],fill=(250,245,220),outline=INK)
    # крюк
    scrib(d,[(900,110),(880,380),(860,470)],14,(70,70,70),2)
    d.arc([700,430,880,640],-20,200,fill=(70,70,70),width=30)
    return im

ims={'gabe':gabe(),'pudge':pudge()}
sheet=Image.new('RGB',(1040,700),(240,240,240))
for i,(n,im) in enumerate(ims.items()):
    im.save(f'icon-{n}.png')
    m=Image.new('L',(460,460),0); ImageDraw.Draw(m).ellipse([0,0,459,459],fill=255)
    sheet.paste(im.resize((460,460),Image.LANCZOS),(30+i*500,20),m)
    m2=Image.new('L',(96,96),0); ImageDraw.Draw(m2).ellipse([0,0,95,95],fill=255)
    sheet.paste(im.resize((96,96),Image.LANCZOS),(212+i*500,540),m2)
sheet.save('sheet2.png')
