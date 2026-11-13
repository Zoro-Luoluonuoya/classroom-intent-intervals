#!/usr/bin/env python3
"""生成 16 课 v14 hand 类事件的人工复核页（13 条）。

数据源全部只读：
  data/replay/batch_v14/<seq>/fsm/<course_id>/events.jsonl
  data/raw/audio_index.csv（seq -> 音频文件名）

产物：data/hand16_review_player.html（用浏览器直接打开，file:// 即可）
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPLAY = ROOT / "data/replay/batch_v14"
INDEX = ROOT / "data/raw/audio_index.csv"
OUT = ROOT / "data/hand16_review_player.html"
TARGET = "invite_hand_raise"


def load_audio_map() -> dict[str, str]:
    with INDEX.open(encoding="utf-8-sig") as fh:
        return {row["序号"]: row["文件名"] for row in csv.DictReader(fh)}


def load_events() -> list[dict]:
    rows = []
    for seq_dir in sorted(REPLAY.iterdir()):
        if not seq_dir.is_dir():
            continue
        for ev_file in seq_dir.glob("fsm/*/events.jsonl"):
            for line in ev_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                types = event.get("intent_types") or []
                if TARGET not in types:
                    continue
                evidence = event.get("evidence") or []
                text = " || ".join(item.get("text", "") for item in evidence)
                rows.append(
                    {
                        "seq": seq_dir.name,
                        "start": round(event["start_ms"] / 1000, 2),
                        "end": round(event["end_ms"] / 1000, 2),
                        "types": types,
                        "text": text,
                        "event_id": event.get("event_id", ""),
                        "status": event.get("status", ""),
                        "segments": len(evidence),
                    }
                )
    rows.sort(key=lambda item: (item["seq"], item["start"]))
    return rows


def build(rows: list[dict], audio: dict[str, str]) -> str:
    data = []
    for idx, row in enumerate(rows, 1):
        filename = audio.get(row["seq"], f"{row['seq']}.mp4")
        data.append(
            {
                "no": idx,
                "course": row["seq"],
                "audio": f"raw/{filename}",
                "start": row["start"],
                "end": row["end"],
                "types": row["types"],
                "text": row["text"],
                "event_id": row["event_id"],
                "status": row["status"],
                "segments": row["segments"],
                "listen_start": max(0.0, row["start"] - 2.0),
                "listen_end": row["end"] + 6.0,
            }
        )
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.replace("__DATA__", payload).replace("__COUNT__", str(len(data)))


TEMPLATE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>16 课 hand 类事件复核（__COUNT__ 条）</title><style>
:root{--bg:#f6f7f9;--card:#fff;--line:#e4e7ec;--text:#1f2328;--muted:#6b7280;--accent:#2563eb;--ok:#0f766e;--warn:#b45309;--bad:#b91c1c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
.wrap{max-width:1240px;margin:0 auto;padding:20px 20px 80px}
h1{font-size:22px;margin:0 0 6px}h2{font-size:15px;margin:22px 0 8px;color:var(--muted);font-weight:600}
.lead{color:var(--muted);font-size:13.5px;margin:0 0 10px}
.player{position:sticky;top:0;z-index:20;background:rgba(255,255,255,.97);backdrop-filter:blur(8px);border:1px solid var(--line);border-radius:14px;padding:13px 15px;margin:12px 0 16px;box-shadow:0 2px 10px rgba(16,24,40,.06)}
.row{display:flex;align-items:center;gap:9px;flex-wrap:wrap}.clock{font-variant-numeric:tabular-nums;font-size:21px;font-weight:650;min-width:112px}
button{font:inherit;cursor:pointer;border:1px solid var(--line);background:#fff;border-radius:9px;padding:6px 11px}button:hover{border-color:#c7ccd6}
.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
audio{width:100%;margin-top:9px;height:38px}
.hint{color:var(--muted);font-size:12.5px;margin-top:7px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13.5px}th,td{padding:9px 10px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}
th{background:#fafbfc;color:var(--muted);font-weight:600;white-space:nowrap}
.num{font-variant-numeric:tabular-nums;color:var(--muted)}
.t button{border:none;background:#eef4ff;color:var(--accent);font-weight:600;padding:4px 8px;border-radius:7px}
.text{max-width:460px}.text .full{display:none;white-space:pre-wrap}.text.open .full{display:block}.text.open .brief{display:none}
.more{font-size:12px;color:var(--accent);cursor:pointer;user-select:none}
.tag{display:inline-block;font-size:12px;border-radius:20px;padding:2px 8px;background:#f1f3f6;color:var(--muted);margin:0 4px 4px 0}
.tag.hot{background:#fff7ed;color:var(--warn)}
.v{display:flex;gap:6px}.v button{padding:4px 12px;font-weight:600}
.v button.on0{background:#fee2e2;border-color:#fca5a5;color:var(--bad)}
.v button.on1{background:#dcfce7;border-color:#86efac;color:#15803d}
.pick{display:none;margin-top:6px}.pick.show{display:block}
.pick label{display:inline-flex;align-items:center;gap:4px;margin-right:9px;font-size:12.5px}
input[type=text]{width:88px;padding:3px 6px;border:1px solid var(--line);border-radius:7px;font:inherit;font-size:12.5px}
tr.active td{background:#f5f9ff}
.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:14px 0}
.pill{background:#eef4ff;color:var(--accent);border-radius:20px;padding:4px 12px;font-weight:600;font-size:13px}
code{background:#eef0f3;padding:1px 5px;border-radius:5px}
</style></head><body><div class="wrap">
<h1>16 课 hand 类事件复核（__COUNT__ 条）</h1>
<p class="lead">这 13 条是 v14 在 001–016 上判为 <code>invite_hand_raise</code> 的事件，<b>尚无人工真值</b>。音频为原始 <code>data/raw/</code> 文件；点时间从事件前 2 秒起播，结束 +6 秒自动暂停。</p>
<p class="lead"><b>判 0</b> = 不是“明确邀请举手作答”；<b>判 1</b> = 是，并勾选真实类型、填学生回答结束时间。判断完点“导出 CSV”，把文件发回即可。</p>
<div class="player">
 <div class="row"><div class="clock" id="clock">0:00.0</div>
 <button class="primary" id="play">▶ 播放/暂停</button><button data-nudge="-5">−5s</button><button data-nudge="5">+5s</button>
 <button data-rate="0.75">0.75×</button><button data-rate="1">1×</button><button data-rate="1.25">1.25×</button><button id="stop">■ 停止</button></div>
 <audio id="au" controls preload="metadata"></audio>
 <div class="hint">当前：<span id="cur">未选择</span>　快捷键：空格 播放/暂停，←/→ ±1s，<b>0 / 1</b> 直接判定当前条</div>
</div>
<div class="bar"><span class="pill" id="prog">已判 0 / __COUNT__</span><button id="export">⬇ 导出 CSV</button><button id="reset">清空本地记录</button><span class="hint">记录自动存在本机浏览器，刷新不丢。</span></div>
<div id="host"></div>
</div><script>const DATA=__DATA__;</script><script>
const au=document.getElementById('au'),clock=document.getElementById('clock'),cur=document.getElementById('cur'),prog=document.getElementById('prog');
const KEY='hand16_review_v1';let store=JSON.parse(localStorage.getItem(KEY)||'{}');let autoStop=null,activeNo=null;
function fmt(t){const r=Math.round(Math.max(0,t||0)*10)/10,m=Math.floor(r/60),s=r-m*60;return m+':'+s.toFixed(1).padStart(4,'0');}
function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function save(){localStorage.setItem(KEY,JSON.stringify(store));count();}
function count(){const n=Object.values(store).filter(v=>v&&v.verdict!==undefined&&v.verdict!==null&&v.verdict!=='').length;prog.textContent='已判 '+n+' / '+DATA.length;}
function paint(no){const r=DATA.find(x=>x.no===no);const rec=store[no]||{};
 const tr=document.querySelector('tr[data-no="'+no+'"]');document.querySelectorAll('tr[data-no]').forEach(x=>x.classList.toggle('active',x.dataset.no==String(no)));
 const b0=tr.querySelector('.b0'),b1=tr.querySelector('.b1');b0.className='b0'+(rec.verdict===0?' on0':'');b1.className='b1'+(rec.verdict===1?' on1':'');
 const pick=tr.querySelector('.pick');pick.classList.toggle('show',rec.verdict===1);
 tr.querySelectorAll('.pick input[type=checkbox]').forEach(cb=>cb.checked=(rec.types||[]).includes(cb.value));
 const et=tr.querySelector('.endtime');if(et&&!et.value&&rec.end)et.value=rec.end;}
function play(no){const r=DATA.find(x=>x.no===no);activeNo=no;autoStop=r.listen_end;cur.textContent=r.course+' · '+fmt(r.start)+'–'+fmt(r.end);
 document.querySelectorAll('tr[data-no]').forEach(tr=>tr.classList.toggle('active',tr.dataset.no==String(no)));
 const go=()=>{au.currentTime=r.listen_start;au.play().catch(()=>{});};
 if(au.dataset.course!==r.course||au.dataset.src!==r.audio){au.dataset.course=r.course;au.dataset.src=r.audio;au.src=r.audio;au.addEventListener('loadedmetadata',go,{once:true});}else{go();}}
function setVerdict(no,v){store[no]=store[no]||{};store[no].verdict=v;if(v===1&&!store[no].types)store[no].types=['invite_hand_raise'];if(v===1&&!store[no].end)store[no].end=DATA.find(x=>x.no===no).end;save();paint(no);}
au.addEventListener('timeupdate',()=>{clock.textContent=fmt(au.currentTime);if(autoStop!==null&&au.currentTime>=autoStop){au.pause();autoStop=null;}});
document.getElementById('play').onclick=()=>au.paused?au.play():au.pause();
document.getElementById('stop').onclick=()=>{au.pause();au.currentTime=0;autoStop=null;};
document.querySelectorAll('[data-nudge]').forEach(b=>b.onclick=()=>{au.currentTime=Math.max(0,au.currentTime+Number(b.dataset.nudge));});
document.querySelectorAll('[data-rate]').forEach(b=>b.onclick=()=>{au.playbackRate=Number(b.dataset.rate);});
document.addEventListener('keydown',e=>{const tag=(e.target.tagName||'').toLowerCase();if(tag==='input'||tag==='textarea')return;
 if(e.code==='Space'){e.preventDefault();au.paused?au.play():au.pause();}
 if(e.code==='ArrowLeft'){e.preventDefault();au.currentTime=Math.max(0,au.currentTime-1);}
 if(e.code==='ArrowRight'){e.preventDefault();au.currentTime+=1;}
 if(e.key==='0'&&activeNo!==null)setVerdict(activeNo,0);
 if(e.key==='1'&&activeNo!==null)setVerdict(activeNo,1);});
const host=document.getElementById('host');let html='<div class="card"><table><thead><tr><th>#</th><th>课程</th><th>时间</th><th>原话（系统证据）</th><th>系统类型</th><th>判定</th><th>备注</th></tr></thead><tbody>';
for(const r of DATA){const brief=r.text.length>110?r.text.slice(0,110)+'…':r.text;
 html+='<tr data-no="'+r.no+'"><td class="num">'+r.no+'</td><td>'+r.course+'</td>'
 +'<td class="t"><button data-play="'+r.no+'">▶ '+fmt(r.start)+'</button><br><small>到 '+fmt(r.end)+'</small></td>'
 +'<td class="text" data-text="'+r.no+'"><span class="brief">'+esc(brief)+'</span><span class="full">'+esc(r.text)+'</span>'
 +(r.text.length>110?'<div class="more" data-more="'+r.no+'">展开全文</div>':'')+'</td>'
 +'<td>'+r.types.map(t=>'<span class="tag '+(t==='invite_hand_raise'?'hot':'')+'">'+esc(t)+'</span>').join('')+'</td>'
 +'<td><div class="v"><button class="b0" data-v0="'+r.no+'">0</button><button class="b1" data-v1="'+r.no+'">1</button></div>'
 +'<div class="pick"><label><input type="checkbox" value="invite_hand_raise">hand</label>'
 +'<label><input type="checkbox" value="invite_stand_answer">stand</label>'
 +'<label><input type="checkbox" value="invite_answer_unspecified">unspecified</label>'
 +'<div style="margin-top:5px">回答结束 <input type="text" class="endtime" placeholder="如 1253.2"></div></div></td>'
 +'<td><input type="text" class="note" placeholder="一句理由" style="width:170px"></td></tr>';}
html+='</tbody></table></div>';host.innerHTML=html;
document.querySelectorAll('[data-play]').forEach(b=>b.onclick=()=>play(Number(b.dataset.play)));
document.querySelectorAll('[data-v0]').forEach(b=>b.onclick=()=>setVerdict(Number(b.dataset.v0),0));
document.querySelectorAll('[data-v1]').forEach(b=>b.onclick=()=>setVerdict(Number(b.dataset.v1),1));
document.querySelectorAll('[data-more]').forEach(b=>b.onclick=()=>{const box=document.querySelector('[data-text="'+b.dataset.more+'"]');box.classList.toggle('open');b.textContent=box.classList.contains('open')?'收起':'展开全文';});
document.querySelectorAll('.pick input[type=checkbox]').forEach(cb=>cb.onchange=()=>{const tr=cb.closest('tr'),no=Number(tr.dataset.no);store[no]=store[no]||{verdict:1};store[no].types=[...tr.querySelectorAll('.pick input[type=checkbox]:checked')].map(x=>x.value);save();});
document.querySelectorAll('.endtime').forEach(inp=>inp.onchange=()=>{const tr=inp.closest('tr'),no=Number(tr.dataset.no);store[no]=store[no]||{verdict:1};store[no].end=inp.value.trim();save();});
document.querySelectorAll('.note').forEach(inp=>inp.onchange=()=>{const tr=inp.closest('tr'),no=Number(tr.dataset.no);store[no]=store[no]||{};store[no].note=inp.value.trim();save();});
document.getElementById('reset').onclick=()=>{if(confirm('清空本机所有判定记录？')){store={};save();location.reload();}};
document.getElementById('export').onclick=()=>{const head=['no','course','event_id','system_start_s','system_end_s','system_types','verdict','human_types','human_end_s','note'];
 const lines=[head.join(',')];for(const r of DATA){const rec=store[r.no]||{};
  const row=[r.no,r.course,r.event_id,r.start,r.end,'"'+r.types.join(';')+'"',rec.verdict??'',(rec.types||[]).join(';'),rec.end||'',(rec.note||'').replace(/"/g,'""')];
  lines.push(row.map(v=>String(v)).join(','));}
 const blob=new Blob(['\ufeff'+lines.join('\n')],{type:'text/csv;charset=utf-8'});const a=document.createElement('a');
 a.href=URL.createObjectURL(blob);a.download='hand16_review.csv';a.click();};
DATA.forEach(r=>{if(store[r.no]){const tr=document.querySelector('tr[data-no="'+r.no+'"]');if(store[r.no].note)tr.querySelector('.note').value=store[r.no].note;if(store[r.no].end)tr.querySelector('.endtime').value=store[r.no].end;}});
count();au.dataset.course=DATA[0].course;au.dataset.src=DATA[0].audio;au.src=DATA[0].audio;play(1);
</script></body></html>"""


def main() -> None:
    audio = load_audio_map()
    rows = load_events()
    OUT.write_text(build(rows, audio), encoding="utf-8")
    print(f"事件 {len(rows)} 条 → {OUT}")
    for row in rows:
        print(f"  {row['seq']} {row['start']:.1f}–{row['end']:.1f}  {row['types']}")


if __name__ == "__main__":
    main()
