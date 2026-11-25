import {useState} from 'react';
export type Candle={symbol:string;timestamp:string;open:number;high:number;low:number;close:number;volume:number};
export default function MarketChart({candles,markers=[]}:{candles:Candle[];markers:{timestamp:string;side:string}[]}){
  const [count,setCount]=useState(60),[overlay,setOverlay]=useState(true),[hover,setHover]=useState<Candle|null>(null);
  const bars=candles.slice(-count);
  if(!bars.length)return <div className="empty">No completed candles recorded. Start the market worker, or start synthetic replay.</div>;
  const lo=Math.min(...bars.map(b=>b.low)),hi=Math.max(...bars.map(b=>b.high)),range=Math.max(hi-lo,.01);
  const y=(price:number)=>20+(hi-price)/range*220;
  let ema=bars[0].close;
  const points=bars.map((b,i)=>{ema+=(b.close-ema)*2/10;return `${45+(i+.5)*850/bars.length},${y(ema)}`}).join(' ');
  return <><div className="form-row"><label>Visible candles<input type="range" min="20" max="120" value={count} onChange={e=>setCount(Number(e.target.value))}/></label><label><input type="checkbox" checked={overlay} onChange={e=>setOverlay(e.target.checked)}/>9 EMA overlay</label><span>{hover?`${hover.timestamp} · O ${hover.open.toFixed(2)} H ${hover.high.toFixed(2)} L ${hover.low.toFixed(2)} C ${hover.close.toFixed(2)} · V ${hover.volume}`:'Hover over a candle for OHLC and volume'}</span></div><svg viewBox="0 0 940 280" role="img" aria-label="Completed OHLC candles with optional EMA and execution markers" style={{width:'100%'}}>
  {[0,.5,1].map(n=><g key={n}><line x1="45" x2="900" y1={20+220*n} y2={20+220*n} stroke="#26313c"/><text x="0" y={25+220*n} fill="#8c9baa" fontSize="10">{(hi-range*n).toFixed(1)}</text></g>)}
  {bars.map((b,i)=>{const x=45+(i+.5)*850/bars.length,color=b.close>=b.open?'#68e0bf':'#ff818e';const marker=markers.find(m=>m.timestamp.slice(0,16)===b.timestamp.slice(0,16));return <g key={b.timestamp} onMouseEnter={()=>setHover(b)}><rect x={x-425/bars.length} y="0" width={850/bars.length} height="250" fill="transparent"/><line x1={x} x2={x} y1={y(b.high)} y2={y(b.low)} stroke={color}/><rect x={x-250/bars.length} width={500/bars.length} y={Math.min(y(b.open),y(b.close))} height={Math.max(1,Math.abs(y(b.open)-y(b.close)))} fill={color}/>{marker&&<text x={x} y={y(b.low)+14} fill="#f3ce7e" fontSize="10">{marker.side==='buy'?'B':'S'}</text>}</g>})}
  {overlay&&<polyline points={points} fill="none" stroke="#b2a6ff" strokeWidth="1.6"/>}<text x="45" y="270" fill="#8c9baa" fontSize="11">{bars[0].timestamp.slice(0,16)} UTC</text><text x="680" y="270" fill="#8c9baa" fontSize="11">{bars.at(-1)!.timestamp.slice(0,16)} UTC</text></svg><p className="panel-note">EMA is seeded at the visible range. B/S markers identify recorded execution minutes. No missing candles are fabricated.</p></>;
}
