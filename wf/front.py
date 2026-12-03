"""Stage S4 (reference for front-mg): the front-bundle.v1 data package and a static page.

front-mg 目前为空。front-bundle.v1 是交给前端的唯一数据契约；本模块另生成一个零依赖的单文件
HTML 作为参考视图（离线可开，CI 制品可直接下载查看）。front-mg 实现后在 pipeline.json 替换。
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

SCHEMA = "front-bundle.v1"


def _timeline(result: dict) -> list[dict]:
    out: list[dict] = []
    for iv in result.get("intervals", []):
        seg = {"startMin": iv["startMin"], "endMin": iv["endMin"], "mode": iv["mode"], "sourceMode": iv.get("sourceMode")}
        if out and out[-1]["mode"] == seg["mode"] and out[-1]["sourceMode"] == seg["sourceMode"] and \
                abs(out[-1]["endMin"] - seg["startMin"]) < 1e-9:
            out[-1]["endMin"] = seg["endMin"]
        else:
            out.append(seg)
    return out


def bundle(case: dict, manifest: dict, result: dict, report: dict, bal: dict) -> dict[str, Any]:
    pf = [{k: p.get(k) for k in ("timeMin", "endMin", "mode", "sourceMode", "criteria", "converged", "iterations",
                                  "vmMin", "vmMax", "lossMW", "violations", "feedback", "crossCheck", "sourceLoadingPct")}
          | {"slack": p.get("slack"), "maxLoadingPct": max((p.get("loadingPct") or {}).values(), default=None),
             "loadMW": (p.get("injections") or {}).get("loadMW")} for p in report["pf"]]
    sc = []
    for c in report["sc"]:
        row = {k: c.get(k) for k in ("signature", "mode", "hours", "inventory", "pccs", "protectionProfile", "energizedBuses")}
        row["results"] = {w: {"status": r.get("status"), "buses": r.get("buses"),
                              "estimate": (r.get("converterEstimate") or {}).get("buses"),
                              "crossCheck": r.get("crossCheck")} for w, r in (c.get("results") or {}).items()}
        sc.append(row)
    return {
        "schema": SCHEMA,
        "case": {"id": case["id"], "title": case.get("title"), "dataClass": case.get("dataClass")},
        "provenance": {"repos": {n: {k: r[k] for k in ("sha", "pinned", "matchesPin", "url")} for n, r in manifest["repos"].items()},
                       "workflowSha": manifest.get("workflowSha"), "tools": manifest.get("tools")},
        "status": {"fsm": manifest["fsm"]["pass3"], "invariants": {k: v["ok"] for k, v in manifest["invariants"].items()},
                   "networkCompliance": (result.get("networkCompliance") or {}).get("status")},
        "timeline": _timeline(result),
        "transitions": [{"timeMin": t["timeMin"], "rule": t["rule"], "status": t["status"], "eventId": t.get("eventId")}
                        for t in result.get("transitions", [])],
        "balance": {"kpis": bal["kpis"], "hourly": bal["hourly"], "resolutionMin": bal.get("resolutionMin")},
        "network": {"engine": report["engine"], "keys": report["network"]["keys"], "coverage": report["coverage"],
                    "pf": pf, "sc": sc, "equipment": report["equipment"], "protection": report["protection"],
                    "protectionAsym": report.get("protectionAsym"),
                    "compliance": report.get("networkCompliance")},
        "findings": report["findings"],
    }


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{color-scheme:light;--page:#f9f9f9;--surface:#ffffff;--ink:#191919;--ink2:#666666;--grid:#e7e7e7;--axis:#c2c2c2;
--ring:rgba(11,11,11,.10);--s1:#257de0;--s2:#f47230;--s3:#00b894;--s4:#f2a600;--good:#0aac23;--warn:#fbb315;--bad:#dc3c3d;--info:#666666}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])){color-scheme:dark;--page:#0b0b0b;--surface:#191919;
--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;--ring:rgba(255,255,255,.10);--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#d28e05;--info:#9c9c9c}}
:root[data-theme="dark"]{color-scheme:dark;--page:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;
--ring:rgba(255,255,255,.10);--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#d28e05;--info:#9c9c9c}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 10px}
.sub{color:var(--ink2);margin:0 0 16px}.card{background:var(--surface);border:1px solid var(--ring);border-radius:10px;padding:16px;margin:0 0 12px}
.chips{display:flex;flex-wrap:wrap;gap:8px}.chip{display:inline-flex;gap:6px;align-items:center;border:1px solid var(--ring);border-radius:999px;padding:2px 10px;background:var(--surface);font-size:13px}
.dot{width:10px;height:10px;border-radius:50%;display:inline-block}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}.tile .l{color:var(--ink2);font-size:12px}.tile .v{font-size:22px;font-weight:600}
.legend{display:flex;flex-wrap:wrap;gap:14px;color:var(--ink2);font-size:12px;margin:6px 0}.sw{width:10px;height:10px;border-radius:2px;display:inline-block;margin-right:5px;vertical-align:-1px}
svg{display:block;width:100%;height:auto}text{fill:var(--ink2);font-size:11px}
table{border-collapse:collapse;width:100%;font-size:12.5px;font-variant-numeric:tabular-nums}th,td{padding:5px 8px;border-bottom:1px solid var(--grid);text-align:left;vertical-align:top}
th{color:var(--ink2);font-weight:600}.scroll{overflow-x:auto}.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}
.sev{font-weight:600}details summary{cursor:pointer;color:var(--ink2)}#tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);border:1px solid var(--ring);
border-radius:8px;padding:6px 9px;font-size:12px;box-shadow:0 4px 14px rgba(0,0,0,.12);display:none;z-index:9;max-width:320px}
</style></head><body><main>
<h1 id="title"></h1><p class="sub" id="subtitle"></p>
<div class="chips" id="chips"></div>
<h2>电量平衡</h2><div class="card"><div class="tiles" id="tiles"></div></div>
<h2>运行方式时间轴</h2><div class="card"><div class="legend" id="tl-legend"></div><svg id="timeline" viewBox="0 0 1000 70" role="img" aria-label="运行方式时间轴（全时段）"></svg>
<div id="zoom-wrap" style="display:none"><div class="legend" id="zoom-label"></div><svg id="zoom" viewBox="0 0 1000 70" role="img" aria-label="运行方式时间轴（事件窗口放大）"></svg></div></div>
<h2>逐时电量</h2><div class="card"><div class="legend" id="en-legend"></div><svg id="energy" viewBox="0 0 1000 260" role="img" aria-label="逐时电量堆叠柱"></svg>
<details><summary>数据表</summary><div class="scroll"><table id="en-table"></table></div></details></div>
<h2>校核发现</h2><div class="card"><div class="scroll"><table id="findings"></table></div></div>
<h2>潮流代表点</h2><div class="card"><div class="scroll"><table id="pf"></table></div></div>
<h2>短路断面（IEC 60909-0:2016）</h2><div class="card"><div class="scroll"><table id="sc"></table></div></div>
<h2>保护灵敏度与设备短路耐受（开断、峰值、短时）</h2><div class="card"><div class="scroll"><table id="prot"></table></div><div class="scroll"><table id="prota" style="margin-top:12px"></table></div><div class="scroll"><table id="equip" style="margin-top:12px"></table></div></div>
<h2>来源与版本</h2><div class="card"><div class="scroll"><table id="prov"></table></div></div>
</main><div id="tip"></div>
<script type="application/json" id="bundle">__BUNDLE__</script>
<script>
const B=JSON.parse(document.getElementById('bundle').textContent);
const $=id=>document.getElementById(id), esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fx=(v,d=3)=>v==null||!isFinite(v)?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:d,minimumFractionDigits:0});
const pct=v=>v==null?'—':(100*v).toFixed(1)+'%';
const tip=$('tip');function showTip(e,h){tip.innerHTML=h;tip.style.display='block';const x=Math.min(e.clientX+14,innerWidth-330);tip.style.left=x+'px';tip.style.top=(e.clientY+14)+'px'}
function hideTip(){tip.style.display='none'}
function bindTip(el,h){el.addEventListener('mousemove',e=>showTip(e,h));el.addEventListener('mouseleave',hideTip);el.setAttribute('tabindex','0');el.setAttribute('aria-label',h.replace(/<[^>]+>/g,' '))}
$('title').textContent=B.case.title||B.case.id;
$('subtitle').textContent=`算例 ${B.case.id} · 数据类别 ${B.case.dataClass||'未标注'} · 求解 ${B.network.engine.label}`+(B.network.engine.crossCheck?` · 对拍 ${B.network.engine.crossCheck}`:'');
const st=(ok,label)=>`<span class="chip"><span class="dot" style="background:var(${ok===true?'--good':ok===false?'--bad':'--warn'})"></span>${ok===true?'✓':ok===false?'✕':'!'} ${esc(label)}</span>`;
const nc=B.status.networkCompliance;
$('chips').innerHTML=st(B.status.fsm.status==='completed',`回放 ${B.status.fsm.status}（至 ${fx(B.status.fsm.throughMin,2)} min）`)+
 st(nc==='compliant'?true:nc==='violated'?false:null,`网络校核 ${nc}`)+
 Object.entries(B.status.invariants).map(([k,v])=>st(v,`不变量 ${k}`)).join('');
const K=B.balance.kpis;const tiles=[['已供电量',fx(K.servedMWh)+' MWh'],['公网购电',fx(K.gridImportMWh)+' MWh'],['上网电量',fx(K.gridExportMWh)+' MWh'],
['新能源发电',fx(K.renewableMWh)+' MWh'],['弃电率',pct(K.curtailmentRate)],['自给率',pct(K.selfSufficiency)],['柴发电量',fx(K.dieselMWh)+' MWh'],
['缺供电量',fx(K.unservedMWh)+' MWh'],['孤网时长',fx((K.modeHours||{}).I,3)+' h'],['储能等效循环',fx(K.storageEquivalentCycles,3)]];
$('tiles').innerHTML=tiles.map(([l,v])=>`<div class="tile"><div class="l">${l}</div><div class="v">${v}</div></div>`).join('');
// ---- timeline (segmented bar: one whole period, parts = modes) ----
const MODES={G:['并网 G','--s1'],I:['孤网 I','--s2'],B:['黑启动 B','--s3'],D:['失电 D','--s4']};
$('tl-legend').innerHTML=Object.entries(MODES).map(([k,[n,c]])=>`<span><span class="sw" style="background:var(${c})"></span>${n}</span>`).join('');
function drawTimeline(svg,t0,t1){const T=B.timeline,W=1000,x=t=>W*(Math.min(Math.max(t,t0),t1)-t0)/(t1-t0);let s='',last=-1e9;
 T.forEach((g,i)=>{if(g.endMin<=t0||g.startMin>=t1)return;const w=Math.max(x(g.endMin)-x(g.startMin)-2,1);
  s+=`<rect data-i="${i}" x="${x(g.startMin)}" y="8" width="${w}" height="28" rx="4" fill="var(${MODES[g.mode][1]})"></rect>`});
 B.transitions.filter(t=>t.rule[0]==='M'&&t.status==='committed'&&t.timeMin>=t0&&t.timeMin<=t1).forEach(t=>{const px=x(t.timeMin);
  s+=`<line x1="${px}" x2="${px}" y1="38" y2="46" stroke="var(--axis)"/>`;
  if(px-last>=70){s+=`<text x="${Math.min(px+2,W-60)}" y="58">${esc(t.rule)} ${fx(t.timeMin,1)} min</text>`;last=px}});
 s+=`<text x="0" y="68">${fx(t0,1)}</text><text x="${W}" y="68" text-anchor="end">${fx(t1,1)} min</text>`;svg.setAttribute('viewBox','0 0 1000 72');svg.innerHTML=s;
 svg.querySelectorAll('rect').forEach(r=>{const g=T[+r.dataset.i];bindTip(r,`<b>${MODES[g.mode][0]}</b> · ${esc(g.sourceMode)}<br>${fx(g.startMin,2)}–${fx(g.endMin,2)} min（${fx((g.endMin-g.startMin)/60,3)} h）`)})}
(function(){const T=B.timeline;if(!T.length)return;const end=T[T.length-1].endMin;drawTimeline($('timeline'),0,end);
 const M=B.transitions.filter(t=>t.rule[0]==='M'&&t.status==='committed').map(t=>t.timeMin);if(!M.length)return;
 const a=Math.min(...M),b=Math.max(...M),pad=Math.max(2,0.25*(b-a));if(b-a+2*pad>=0.25*end)return;
 const t0=Math.max(0,a-pad),t1=Math.min(end,b+pad);$('zoom-wrap').style.display='block';
 $('zoom-label').textContent=`事件窗口放大：${fx(t0,1)}–${fx(t1,1)} min（全时段 ${fx(end,0)} min 中主模式转换集中在此）`;drawTimeline($('zoom'),t0,t1)})();
// ---- hourly energy: supply stacked above the baseline, sinks below ----
const SER=[['gridImportMWh','公网购电','--s1',1],['storageDischargeMWh','储能放电','--s2',1],['renewableMWh','新能源','--s3',1],['dieselMWh','柴发','--s4',1],
['gridExportMWh','上网','--s1',-1],['storageChargeMWh','储能充电','--s2',-1]];
$('en-legend').innerHTML=SER.slice(0,4).map(([k,n,c])=>`<span><span class="sw" style="background:var(${c})"></span>${n}</span>`).join('')+'<span>基线以下：上网（蓝）、储能充电（橙）· 单位 MWh/h</span>';
(function(){const H=B.balance.hourly,svg=$('energy'),W=1000,L=46,R=8,T=10,Bm=26,h=260-T-Bm;
 let up=0,dn=0;H.forEach(r=>{up=Math.max(up,SER.filter(s=>s[3]>0).reduce((a,s)=>a+r[s[0]],0));dn=Math.max(dn,SER.filter(s=>s[3]<0).reduce((a,s)=>a+r[s[0]],0))});
 const nice=v=>{if(v<=0)return 0;const p=Math.pow(10,Math.floor(Math.log10(v)));return Math.ceil(v/p*2)/2*p};up=nice(up)||1;dn=nice(dn);
 const y0=T+h*up/(up+dn),sc=h/(up+dn),n=H.length,band=(W-L-R)/n,bw=Math.max(1,Math.min(24,band-2));let s='';
 const ticks=[0,up/2,up,-dn].filter((v,i,a)=>a.indexOf(v)===i&&(v>=0||dn>0));
 ticks.forEach(v=>{const y=y0-v*sc;s+=`<line x1="${L}" x2="${W-R}" y1="${y}" y2="${y}" stroke="${v===0?'var(--axis)':'var(--grid)'}"/><text x="${L-6}" y="${y+4}" text-anchor="end">${fx(v,2)}</text>`});
 // 4px rounded data-end on the outermost segment only, square at the baseline; 2px surface gap between segments.
 const seg=(x,y,w,h,round,dir)=>{h=Math.max(h,0.5);const r=round?Math.min(4,w/2,h):0;
  if(!r)return `M${x},${y}h${w}v${h}h${-w}z`;
  return dir>0?`M${x},${y+h}v${-(h-r)}q0,${-r} ${r},${-r}h${w-2*r}q${r},0 ${r},${r}v${h-r}z`
             :`M${x},${y}v${h-r}q0,${r} ${r},${r}h${w-2*r}q${r},0 ${r},${-r}v${-(h-r)}z`};
 H.forEach((r,i)=>{const cx=L+band*i+(band-bw)/2;let a=0,b=0;
  const pos=SER.filter(s=>s[3]>0&&r[s[0]]>1e-12),neg=SER.filter(s=>s[3]<0&&r[s[0]]>1e-12);
  pos.forEach(([k,,c],j)=>{const v=r[k],hh=v*sc,y=y0-a*sc-hh;s+=`<path d="${seg(cx,y+(j===pos.length-1?0:2),bw,hh-(j===pos.length-1?0:2),j===pos.length-1,1)}" fill="var(${c})"></path>`;a+=v});
  neg.forEach(([k,,c],j)=>{const v=r[k],hh=v*sc,y=y0+b*sc;s+=`<path d="${seg(cx,y+(j===0?0:2),bw,hh-(j===0?0:2),j===neg.length-1,-1)}" fill="var(${c})" opacity=".55"></path>`;b+=v});
  if(n<=48&&i%Math.ceil(n/12)===0)s+=`<text x="${cx+bw/2}" y="${260-8}" text-anchor="middle">${fx(r.startMin/60,1)}h</text>`;
  s+=`<rect class="hit" data-i="${i}" x="${L+band*i}" y="${T}" width="${band}" height="${h}" fill="transparent"></rect>`});
 svg.innerHTML=s;svg.querySelectorAll('rect.hit').forEach(el=>{const r=H[+el.dataset.i];
  bindTip(el,`<b>${fx(r.startMin/60,2)}–${fx(r.endMin/60,2)} h</b><br>`+SER.map(([k,n])=>`${n} ${fx(r[k])} MWh`).join('<br>')+`<br>已供 ${fx(r.servedMWh)} · 缺供 ${fx(r.unservedMWh)} MWh<br>孤网 ${fx(r.islandMin,2)} min`)});
 $('en-table').innerHTML='<tr><th>时段 (h)</th>'+SER.map(s=>`<th>${s[1]}</th>`).join('')+'<th>需求</th><th>已供</th><th>缺供</th><th>孤网 min</th></tr>'+
  H.map(r=>`<tr><td>${fx(r.startMin/60,2)}–${fx(r.endMin/60,2)}</td>`+SER.map(s=>`<td>${fx(r[s[0]])}</td>`).join('')+
  `<td>${fx(r.demandMWh)}</td><td>${fx(r.servedMWh)}</td><td>${fx(r.unservedMWh)}</td><td>${fx(r.islandMin,2)}</td></tr>`).join('')})();
// ---- tables ----
const SEV={error:['--bad','✕ 错误'],warning:['--warn','! 警告'],info:['--info','i 提示']};
$('findings').innerHTML='<tr><th>级别</th><th>代码</th><th>说明</th></tr>'+(B.findings.length?B.findings.map(f=>`<tr><td class="sev" style="white-space:nowrap"><span class="dot" style="background:var(${SEV[f.severity][0]})"></span> ${SEV[f.severity][1]}</td><td class="mono">${esc(f.code)}</td><td>${esc(f.message)}</td></tr>`).join(''):'<tr><td colspan="3">无</td></tr>');
const vio=p=>(p.violations||[]).map(v=>`${esc(v.element)} ${esc(v.quantity)}=${fx(v.value,4)}（限 ${fx(v.limit,4)}）`).join('<br>')||'—';
$('pf').innerHTML='<tr><th>起点 min</th><th>方式</th><th>判据</th><th>负荷 MW</th><th>Vmin/Vmax p.u.</th><th>最大支路负载率</th><th>参考源负载率</th><th>网损 kW</th><th>账本差 kW</th><th>越限</th><th>回传</th><th>对拍 |ΔV|</th></tr>'+
 B.network.pf.map(p=>`<tr><td>${fx(p.timeMin,2)}</td><td>${esc(p.mode)} ${esc(p.sourceMode)}</td><td>${esc((p.criteria||[]).join(', '))}</td><td>${fx(p.loadMW)}</td>`+
 `<td>${p.converged?fx(p.vmMin,4)+' / '+fx(p.vmMax,4):'未收敛'}</td><td>${p.maxLoadingPct==null?'—':fx(p.maxLoadingPct,1)+'%'}</td>`+
 `<td>${Object.entries(p.sourceLoadingPct||{}).map(([k,v])=>esc(k)+' '+fx(v,1)+'%').join('<br>')||'—'}</td><td>${p.lossMW==null?'—':fx(p.lossMW*1000,1)}</td>`+
 `<td>${p.slack&&p.slack.gapMW!=null?fx(p.slack.gapMW*1000,1):'—'}</td><td>${vio(p)}</td><td>${esc((p.feedback||{}).status||'—')}</td>`+
 `<td>${p.crossCheck&&p.crossCheck.maxAbsDvmPu!=null?Number(p.crossCheck.maxAbsDvmPu).toExponential(1):'—'}</td></tr>`).join('');
const buses=[...new Set(B.network.sc.flatMap(c=>c.energizedBuses||[]))];
$('sc').innerHTML='<tr><th>方式</th><th>时长 h</th><th>在线源</th><th>PCC</th>'+buses.map(b=>`<th>${esc(b)}<br>Ik″ max / min kA</th>`).join('')+'</tr>'+
 B.network.sc.map(c=>{const mx=c.results.max||{},mn=c.results.min||{};const cell=b=>{const a=(mx.buses||{})[b],z=(mn.buses||{})[b];
  if(mx.status!=='ok'){const e=(mx.estimate||{})[b],f=(mn.estimate||{})[b];return e?`<span title="变流器限流估算，非 IEC 60909">≈${fx(e.ikssKA)} / ≈${fx(f&&f.ikssKA)}*</span>`:'—'}
  return a?`${fx(a.ikssKA)} / ${z&&mn.status==='ok'?fx(z.ikssKA):(mn.estimate&&mn.estimate[b]?'≈'+fx(mn.estimate[b].ikssKA)+'*':'—')}`:'—'};
  return `<tr><td>${esc(c.mode)}</td><td>${fx(c.hours,3)}</td><td>${(c.inventory||[]).map(i=>esc(i[1]+':'+i[2].slice(0,10))).join('<br>')}</td>`+
  `<td>${(c.pccs||[]).map(p=>p[1]?'合':'分').join('')}</td>`+buses.map(b=>`<td>${cell(b)}</td>`).join('')+'</tr>'}).join('')+
 `<tr><td colspan="${4+buses.length}" style="color:var(--ink2)">* 只有全功率变流器（及异步电动机）的断面 IEC 60909 等效电压源法不适用，≈ 为限流估算：变流器 k·Ir 加 max 工况的电动机 c·Un/(√3·Z_M)，同相相加（非标准方法，仅提示风险）。min 工况按 perunit/pandapower 口径不计变流器和电动机贡献。</td></tr>`;
$('prot').innerHTML='<tr><th>保护</th><th>故障点</th><th>动作值 A</th><th>门槛</th><th>各断面灵敏系数</th><th>结论</th></tr>'+B.network.protection.map(p=>
 `<tr><td>${esc(p.id)}</td><td>${esc(p.faultBus)}</td><td>${fx(p.pickupA,0)}</td><td>${fx(p.kSenMin,2)}</td><td>${p.sections.map(s=>`${esc(s.mode)}（${fx(s.hours,3)} h）: ${s.kSen==null?'—':fx(s.kSen,2)}${s.method&&s.method.startsWith('converter')?'*':''}`).join('<br>')}</td>`+
 `<td>${p.status==='ok'?'✓ 满足':p.status==='insufficient'?'✕ 不足':'? 未知'}</td></tr>`).join('');
const PA=B.network.protectionAsym;
const negw=w=>!w.byNegative?'—':Object.values(w.byNegative).map(g=>`${esc(g.text)}${g.meetsRequirement?'':'<small>（不满足采购要求）</small>'}：[${g.lo==null?'—':fx(g.lo,3)}, ${g.hi==null?'—':fx(g.hi,3)}] ${g.status==='ok'?'✓':g.status==='infeasible'?'✕':'?'}`).join('<br>');
$('prota').innerHTML=!PA?'':'<tr><th>保护（不对称故障复核）</th><th>功能</th><th>下限</th><th>上限</th><th>单位</th><th>依据（取最紧的断面）</th><th>按变流器负序策略（正交扫描）</th><th>结论</th></tr>'+PA.map(w=>{
 const gap=x=>(x.hi==null?Infinity:x.hi)-(x.lo==null?0:x.lo);
 const s=[...w.sections].sort((a,c)=>gap(a)-gap(c))[0]||{};
 return `<tr><td>${esc(w.bay)}</td><td>${esc(w.formula)} ${esc(w.function)}</td><td>${w.lo==null?'—':fx(w.lo,3)}</td><td>${w.hi==null?'—':fx(w.hi,3)}</td><td>${esc(w.unit)}</td>`+
 `<td>${esc(s.basisLo||'')}<br>${esc(s.basisHi||'')}</td><td>${negw(w)}</td><td>${w.status==='ok'?'✓ 有解':w.status==='infeasible'?'✕ 无解':'? 未知'}</td></tr>`}).join('')+
 `<tr><td colspan="8" style="color:var(--ink2)">perunit.fault_study：各电源在自身内电势后，变流器按控制与限流（构网虚拟阻抗、跟网无功电流支撑），负序按“抑制”“导纳”取样，零序含线路对地电容、附加电缆电容、小电阻与消弧线圈；参数区间端点逐个取样，窗口下限取各样本与断面最大、上限取最小（公式同 tr4 mgflow/protection.py）。“按变流器负序策略”把全部样本的光伏、储能负序模型分别换成各选项组合后重算窗口，用来判断向厂家确认负序控制策略能否改变结论。</td></tr>`;
const okm=s=>s==='ok'?'✓':s==='violated'?'✕':'?';
const est=m=>(m||'').startsWith('estimate')?' ≈':'';
$('equip').innerHTML='<tr><th>母线</th><th>额定开断 kA</th><th>最大 Ik″ kA</th><th>开断</th><th>峰值耐受 kA</th><th>最大 i<sub>p</sub> kA</th><th>峰值</th><th>T<sub>k</sub> s</th><th>允许 I<sub>th</sub> kA</th><th>最大 I<sub>th</sub> kA</th><th>短时耐受</th><th>依据</th></tr>'+B.network.equipment.map(e=>{
 const p=e.peak||{},t=e.thermal||{};
 return `<tr><td>${esc(e.bus)}</td><td>${fx(e.ratingKA,1)}</td><td>${fx(e.maxIkssKA)}${est(e.method)}${e.maxFrom==='modes'?'<br><small title="调度轨迹之外的方式">'+esc(e.atMode)+'</small>':''}</td><td>${okm(e.status)} ${esc(e.status)}</td>`+
 (e.peak?`<td>${fx(p.ratedKA,1)}</td><td>${fx(p.maxIpKA)}${est(p.method)}</td><td>${okm(p.status)}</td>`:'<td colspan="3" style="color:var(--ink2)">未给额定值</td>')+
 (e.thermal?`<td>${fx(t.tkS,2)}</td><td>${fx(t.allowedKA,2)}</td><td>${fx(t.maxIthKA)}${est(t.method)}</td><td>${okm(t.status)}</td>`:'<td colspan="4" style="color:var(--ink2)">未给额定值</td>')+
 `<td>${esc(e.basis||'')}${e.clearingBasis?'<br>'+esc(e.clearingBasis):''}</td></tr>`}).join('')+
 `<tr><td colspan="12" style="color:var(--ink2)">i<sub>p</sub> 按 perunit 口径：√2·(κ·I″k,电压源 + I″k,变流器)，变流器部分不乘 κ。I<sub>th</sub> = I″k·√(m+n)，n = 1，T<sub>k</sub> 为故障持续时间（后备保护动作时间 + 断路器全分闸时间）；允许值按 IEC 60865-1：T<sub>k</sub> ≤ T<sub>kr</sub> 取 I<sub>thr</sub>，否则 I<sub>thr</sub>·√(T<sub>kr</sub>/T<sub>k</sub>)。≈ 为限流估算断面。最大 Ik″ 下的小字为方式包络（全部合法方式与 N-1 后继方式）里给出最大值的开关组合（+ 合、− 分），没有小字的出自调度轨迹断面。</td></tr>`;
$('prov').innerHTML='<tr><th>仓库</th><th>使用的提交</th><th>固定的提交</th><th>一致</th></tr>'+Object.entries(B.provenance.repos).map(([n,r])=>
 `<tr><td>${esc(n)}</td><td class="mono">${esc((r.sha||'—').slice(0,12))}</td><td class="mono">${esc((r.pinned||'').slice(0,12))}</td><td>${r.matchesPin===true?'✓':r.matchesPin===false?'✕':'—'}</td></tr>`).join('')+
 `<tr><td>模型键</td><td class="mono" colspan="3">${esc(JSON.stringify(B.network.keys))}</td></tr>`;
</script></body></html>
"""


def write_html(bundle_obj: dict, path: Path) -> Path:
    data = json.dumps(bundle_obj, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape(f"{bundle_obj['case'].get('id')} 工作流结果")
    page = PAGE.replace("__TITLE__", title).replace("__BUNDLE__", data)
    path = Path(path)
    path.write_text(page, encoding="utf-8")
    return path
