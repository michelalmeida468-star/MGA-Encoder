"""PCM validation of all internal MGA DSP presets."""
import json, math, unittest
import numpy as np
from dsp import PRESETS, NEUTRO, Processor

SR, BLOCK = 48000, 480

def signals():
    rng=np.random.default_rng(20261211)
    t=np.arange(SR*8,dtype=np.float64)/SR
    music=(.15*np.sin(2*np.pi*55*t)+.12*np.sin(2*np.pi*110*t)+
           .10*np.sin(2*np.pi*440*t)+.08*np.sin(2*np.pi*1000*t)+
           .07*np.sin(2*np.pi*2800*t)+.04*np.sin(2*np.pi*6500*t)+
           .012*rng.standard_normal(len(t)))
    music*=.72+.22*np.sin(2*np.pi*.7*t)**2
    tv=np.arange(SR*6,dtype=np.float64)/SR
    f0=115+9*np.sin(2*np.pi*2.1*tv)
    phase=2*np.pi*np.cumsum(f0)/SR
    voice=sum((.20/h)*np.sin(h*phase) for h in range(1,24))
    voice+=(.18*np.sin(2*np.pi*720*tv)+.12*np.sin(2*np.pi*1450*tv)+
            .08*np.sin(2*np.pi*2850*tv)) 
    syll=.25+.75*np.maximum(0,np.sin(2*np.pi*3.2*tv))**1.5
    voice=voice*syll+.025*rng.standard_normal(len(tv))*(np.sin(2*np.pi*.8*tv)>.35)
    td=np.arange(SR*8,dtype=np.float64)/SR
    dyn=np.zeros_like(td)
    for a,b,g in ((0,2,.035),(2,4,.35),(4,6,.09),(6,8,.55)):
        m=(td>=a)&(td<b)
        dyn[m]=g*(np.sin(2*np.pi*90*td[m])+.55*np.sin(2*np.pi*900*td[m])+
                  .3*np.sin(2*np.pi*4200*td[m]))
    def st(x):
        x=np.clip(x,-.9,.9).astype(np.float32)
        return np.column_stack((x,(.91*x+.025*np.roll(x,17)).astype(np.float32)))
    return {"musica_multibanda":st(music),"voz_sintetica":st(voice),
            "variacao_dinamica":st(dyn)}

def db(x): return 20*math.log10(max(float(x),1e-12))

def run(name, sources):
    p=Processor(None,None); p.set_preset(name); report={}
    for label,src in sources.items():
        out=[]
        for i in range(0,len(src)-BLOCK+1,BLOCK):
            y=p.process(src[i:i+BLOCK],SR)
            y=p.apply_limiter(p.apply_output_gain(y))
            out.append(y.copy())
        y=np.concatenate(out); x=src[:len(y)]
        d=y.astype(np.float64)-x.astype(np.float64)
        xr=x.astype(np.float64); yr=y.astype(np.float64)
        report[label]={
          "entrada_rms_dbfs":round(db(np.sqrt(np.mean(xr*xr))),3),
          "saida_rms_dbfs":round(db(np.sqrt(np.mean(yr*yr))),3),
          "diferenca_rms_db_relativa":round(db(np.sqrt(np.mean(d*d))/max(np.sqrt(np.mean(xr*xr)),1e-12)),3),
          "correlacao":round(float(np.corrcoef(xr.ravel(),yr.ravel())[0,1]),6),
          "amostras_alteradas_pct":round(100*np.count_nonzero(np.abs(d)>1e-7)/d.size,3)}
    return report,p.faulted,p.last_error

class AllPresetPCMTests(unittest.TestCase):
    def test_all_23_presets_on_audio_pcm(self):
        self.assertEqual(len(PRESETS),23,"A contagem de presets mudou; revisar cobertura.")
        src=signals(); result={"sample_rate_hz":SR,"block_frames":BLOCK,"presets":{}}
        for name in PRESETS:
            with self.subTest(preset=name):
                metrics,fault,error=run(name,src)
                result["presets"][name]={"status":"DSP_FAULT" if fault else "OK",
                                         "error":error,"signals":metrics}
                self.assertFalse(fault,f"{name}: {error}")
                deltas=[v["diferenca_rms_db_relativa"] for v in metrics.values()]
                if name==NEUTRO:
                    self.assertLess(max(deltas),-70.0,"Neutro modificou excessivamente o PCM.")
                else:
                    self.assertGreater(max(deltas),-60.0,f"{name} não alterou o PCM de forma mensurável.")
        with open("dsp_preset_audio_report.json","w",encoding="utf-8") as f:
            json.dump(result,f,ensure_ascii=False,indent=2)
        print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__": unittest.main(verbosity=2)
