"""sRGB (encoded) <-> CIELAB D65, circular hue geometry, and CIEDE2000."""

import numpy as np

# Relative sRGB/Rec.709 to XYZ, D65. No Bradford transform: Lab is explicitly D65.
RGB_XYZ = np.array([[.4124564,.3575761,.1804375],
                    [.2126729,.7151522,.0721750],
                    [.0193339,.1191920,.9503041]])
WHITE = RGB_XYZ @ np.ones(3)
INV = np.linalg.inv(RGB_XYZ)

def rgb_to_lab(rgb):
    rgb = np.asarray(rgb,dtype=np.float64)
    linear = np.where(rgb <= .04045, rgb/12.92, ((np.maximum(rgb,0)+.055)/1.055)**2.4)
    xyz = linear @ RGB_XYZ.T / WHITE
    d = 6/29
    f = np.where(xyz>d**3,np.cbrt(xyz),xyz/(3*d*d)+4/29)
    x,y,z = np.moveaxis(f,-1,0)
    return np.stack((116*y-16,500*(x-y),200*(y-z)),axis=-1)

def lab_to_rgb(lab):
    l,a,b = np.moveaxis(np.asarray(lab,dtype=np.float64),-1,0)
    y=(l+16)/116
    f=np.stack((y+a/500,y,y-b/200),axis=-1)
    d=6/29
    xyz=np.where(f>d,f**3,3*d*d*(f-4/29))*WHITE
    lin=xyz @ INV.T
    return np.where(lin<=.0031308,12.92*lin,1.055*np.maximum(lin,0)**(1/2.4)-.055)

def lch(lab):
    l,a,b=np.moveaxis(np.asarray(lab,dtype=np.float64),-1,0)
    return np.stack((l,np.hypot(a,b),np.mod(np.degrees(np.arctan2(b,a)),360)),axis=-1)

def hue_distance(a,b):
    return np.abs((np.asarray(a)-np.asarray(b)+180)%360-180)

def delta_e00(lab1,lab2):
    """CIEDE2000, kL=kC=kH=1. Broadcast over leading dimensions.
    Formula per Sharma, Wu & Dalal (2005), DOI 10.1002/col.20070.
    """
    L1,a1,b1=np.moveaxis(np.asarray(lab1,dtype=np.float64),-1,0)
    L2,a2,b2=np.moveaxis(np.asarray(lab2,dtype=np.float64),-1,0)
    C1=np.hypot(a1,b1); C2=np.hypot(a2,b2)
    Cbar=(C1+C2)/2
    G=.5*(1-np.sqrt(Cbar**7/(Cbar**7+25**7)))
    a1p=(1+G)*a1; a2p=(1+G)*a2
    C1p=np.hypot(a1p,b1); C2p=np.hypot(a2p,b2)
    h1p=np.where(C1p==0,0,np.mod(np.degrees(np.arctan2(b1,a1p)),360))
    h2p=np.where(C2p==0,0,np.mod(np.degrees(np.arctan2(b2,a2p)),360))
    dl=L2-L1; dc=C2p-C1p
    dh=h2p-h1p
    dh=np.where(C1p*C2p==0,0,np.where(dh>180,dh-360,np.where(dh< -180,dh+360,dh)))
    dH=2*np.sqrt(C1p*C2p)*np.sin(np.radians(dh/2))
    lb=(L1+L2)/2; cb=(C1p+C2p)/2
    hsum=h1p+h2p
    hb=np.where(C1p*C2p==0,hsum,np.where(np.abs(h1p-h2p)<=180,hsum/2,
        np.where(hsum<360,(hsum+360)/2,(hsum-360)/2)))
    cos=lambda x:np.cos(np.radians(x))
    T=1-.17*cos(hb-30)+.24*cos(2*hb)+.32*cos(3*hb+6)-.20*cos(4*hb-63)
    Sl=1+.015*(lb-50)**2/np.sqrt(20+(lb-50)**2)
    Sc=1+.045*cb; Sh=1+.015*cb*T
    theta=30*np.exp(-((hb-275)/25)**2)
    Rc=2*np.sqrt(cb**7/(cb**7+25**7)); Rt=-Rc*np.sin(np.radians(2*theta))
    x=dl/Sl;y=dc/Sc;z=dH/Sh
    return np.sqrt(np.maximum(0,x*x+y*y+z*z+Rt*y*z))

def ou_luo_pair(lab1,lab2):
    """Ou & Luo (2006), Eq. 11. Two isolated colors under study conditions.
    Return uncalibrated model subterms; NOT a score for a photograph.
    """
    a=np.asarray(lab1,dtype=float);b=np.asarray(lab2,dtype=float)
    L1,C1,H1=lch(a);L2,C2,H2=lch(b)
    dC=C1-C2
    dH2=max(0.0,float(((a[1:]-b[1:])**2).sum()-dC*dC))
    chromatic_distance=np.sqrt(dH2+(dC/1.46)**2)
    hc=.04+.53*np.tanh(.8-.045*chromatic_distance)
    hl_sum=.28+.54*np.tanh(-3.88+.029*(L1+L2))
    hl_diff=.14+.15*np.tanh(-2+.2*abs(L1-L2))
    def hue_part(L,C,H):
        # Exact neutral has undefined hue; use deterministic 0 deg convention.
        if C<1e-8:H=0
        ec=.5+.5*np.tanh(-2+.5*C)
        hs=-.08-.14*np.sin(np.radians(H+50))-.07*np.sin(np.radians(2*H+90))
        z=(90-H)/10
        ey=(.22*L-12.8)/10*np.exp(z-np.exp(z))
        return ec*(hs+ey)
    hh=hue_part(L1,C1,H1)+hue_part(L2,C2,H2)
    return {"raw_pair_model_ch":float(hc+hl_sum+hl_diff+hh),
            "chromatic_term":float(hc),"lightness_sum_term":float(hl_sum),
            "lightness_difference_term":float(hl_diff),"hue_term":float(hh)}
