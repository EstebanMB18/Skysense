import React, {useEffect, useMemo, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {
  Activity, AlertTriangle, Bell, CloudSun, Database, Droplets, Gauge,
  History, Home, LogOut, MapPinned, Radio, Settings, ShieldCheck,
  Thermometer, Users, Wind, Wrench, RefreshCw, UserCircle, Eye, Server,
  ChevronDown, CheckCircle2, Clock3
} from 'lucide-react';
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis
} from 'recharts';
import {MapContainer, Marker, Popup, TileLayer} from 'react-leaflet';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import './styles.css';

const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000/api/v1';

// Vite no copia automáticamente los iconos Leaflet clásicos en algunos builds.
// Usamos un marcador SVG embebido para que funcione sin assets extra.
const markerIcon = new L.DivIcon({
  className: 'skysense-marker',
  html: '<div class="markerPulse"><div class="markerCore">☁</div></div>',
  iconSize: [42,42], iconAnchor: [21,38], popupAnchor: [0,-36]
});

const ROLE_LABELS = {
  ADMIN: 'Administrador', OPERATOR: 'Operador',
  MAINTENANCE: 'Mantenimiento', VIEWER: 'Consulta'
};

const ROLE_NAV = {
  ADMIN: ['Resumen','Estaciones','Históricos','Alertas','Health','Administración'],
  OPERATOR: ['Resumen','Estaciones','Históricos','Alertas'],
  MAINTENANCE: ['Resumen','Estaciones','Health'],
  VIEWER: ['Resumen','Estaciones','Históricos']
};

const NAV_ICONS = {
  Resumen: Home, Estaciones: Radio, Históricos: History,
  Alertas: Bell, Health: Activity, Administración: Settings
};



function App(){
  const [token,setToken] = useState(sessionStorage.getItem('access_token'));
  const [me,setMe] = useState(null);
  const [page,setPage] = useState('Resumen');
  const [stations,setStations] = useState([]);
  const [selected,setSelected] = useState('SKY-001');
  const [latest,setLatest] = useState(null);
  const [history,setHistory] = useState([]);
  const [alerts,setAlerts] = useState([]);
  const [health,setHealth] = useState(null);
  const [users,setUsers] = useState([]);
  const [systemHealth,setSystemHealth] = useState(null);
  const [error,setError] = useState('');
  const [loading,setLoading] = useState(false);
  const [refreshSeconds,setRefreshSeconds]=useState(()=>{const n=Number(localStorage.getItem('skysense.refreshSeconds'));return [5,10,15,30,60,120].includes(n)?n:10});
  function changeRefresh(n){setRefreshSeconds(n);localStorage.setItem('skysense.refreshSeconds',String(n));}
  const refreshBusy=useRef(false);
  const refreshFlight=useRef(null);

  const headers = useMemo(()=> token ? {Authorization:`Bearer ${token}`} : {},[token]);

  async function request(path, options={}, allowRefresh=true){
    const currentToken=sessionStorage.getItem('access_token');
    const r=await fetch(API+path,{...options,credentials:'include',headers:{...headers,...(currentToken?{Authorization:`Bearer ${currentToken}`} : {}),...(options.headers||{})}});
    if(r.status===401 && allowRefresh && path!=='/auth/refresh'){
      let freshToken=sessionStorage.getItem('access_token');
      if(!freshToken || freshToken===currentToken){
        if(!refreshFlight.current){
          refreshFlight.current=(async()=>{
            const rr=await fetch(API+'/auth/refresh',{method:'POST',credentials:'include'});
            if(!rr.ok)return null;
            const fresh=await rr.json();
            sessionStorage.setItem('access_token',fresh.access_token);
            setToken(fresh.access_token);
            return fresh.access_token;
          })().finally(()=>{refreshFlight.current=null});
        }
        freshToken=await refreshFlight.current;
      }
      if(freshToken){
        const retryHeaders={...(options.headers||{}),Authorization:`Bearer ${freshToken}`};
        const retry=await fetch(API+path,{...options,credentials:'include',headers:retryHeaders});
        if(retry.ok)return retry.status===204?null:retry.json();
        if(retry.status!==401)throw new Error(`HTTP ${retry.status}`);
      }
      logout(false); throw new Error('La sesión expiró. Ingresa nuevamente.');
    }
    if(!r.ok){let detail='';try{detail=(await r.json()).detail}catch{};throw new Error(detail||`HTTP ${r.status}`)}
    if(r.status===204)return null;
    return r.json();
  }

  async function loadProfile(){
    if(!token)return;
    try{const profile=await request('/auth/me');setMe(profile);}
    catch(e){setError(e.message)}
  }

  async function refreshAll(code=selected){
    if(!token || refreshBusy.current)return;
    refreshBusy.current=true;
    setLoading(true); setError('');
    try{
      const [s,a,sys] = await Promise.all([request('/stations'),request('/alerts'),fetch(API+'/system/health').then(r=>r.json())]);
      const cleanStations=(s||[]).filter(x=>String(x.station_code||'').startsWith('SKY-'));
      setStations(cleanStations); setAlerts(a||[]); setSystemHealth(sys);
      const actualCode=cleanStations.some(x=>x.station_code===code)?code:(cleanStations[0]?.station_code||code);
      setSelected(actualCode);
      const results=await Promise.allSettled([
        request(`/stations/${actualCode}/latest`),
        request(`/stations/${actualCode}/history?limit=48`),
        request(`/stations/${actualCode}/health`)
      ]);
      setLatest(results[0].status==='fulfilled'?results[0].value:null);
      setHistory(results[1].status==='fulfilled'?[...results[1].value].reverse():[]);
      setHealth(results[2].status==='fulfilled'?results[2].value:null);
      if(me?.role==='ADMIN'){
        try{setUsers(await request('/users'))}catch{}
      }
    }catch(e){setError(e.message)}finally{refreshBusy.current=false;setLoading(false)}
  }

  async function logout(callApi=true){
    if(callApi && token){try{await fetch(API+'/auth/logout',{method:'POST',credentials:'include',headers:{Authorization:`Bearer ${token}`}})}catch{}}
    sessionStorage.removeItem('access_token');setToken(null);setMe(null);setPage('Resumen');
  }

  useEffect(()=>{loadProfile()},[token]);
  useEffect(()=>{
    if(!me || !token)return;
    refreshAll(selected);
    const timer=setInterval(()=>refreshAll(selected),refreshSeconds*1000);
    return ()=>clearInterval(timer);
  },[me,selected,token,refreshSeconds]);

  if(!token) return <Login onLogin={(t)=>{sessionStorage.setItem('access_token',t);setToken(t)}}/>;
  if(!me) return <div className="boot"><CloudSun size={52}/><b>Abriendo SkySense...</b></div>;

  const allowed=ROLE_NAV[me.role]||ROLE_NAV.VIEWER;
  if(!allowed.includes(page)) setTimeout(()=>setPage('Resumen'),0);
  const station=stations.find(s=>s.station_code===selected)||stations[0];
  const activeAlerts=alerts.filter(a=>a.status==='ACTIVE');

  return <div className="appShell">
    <Sidebar role={me.role} allowed={allowed} page={page} setPage={setPage} onLogout={logout}/>
    <main className="content">
      <Topbar me={me} station={selected} stations={stations} setStation={setSelected} loading={loading} onRefresh={()=>refreshAll(selected)} systemHealth={systemHealth} refreshSeconds={refreshSeconds} changeRefresh={changeRefresh}/>
      {error&&<div className="errorBanner">{error}</div>}
      {page==='Resumen'&&<Dashboard station={station} latest={latest} history={history} alerts={alerts} health={health} activeAlerts={activeAlerts} stations={stations}/>} 
      {page==='Estaciones'&&<StationsPage stations={stations} selected={selected} canCreate={me.role==='ADMIN'} onCreate={async data=>{const node=await request("/stations",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});setStations(old=>[...old.filter(x=>x.station_code!==node.station_code),node]);return node;}} setSelected={(v)=>{setSelected(v);setPage('Resumen')}}/>}
      {page==='Históricos'&&<HistoryPage history={history} station={selected}/>} 
      {page==='Alertas'&&<AlertsPage alerts={alerts} role={me.role} onClose={async id=>{await request(`/alerts/${id}`,{method:'PATCH'});refreshAll(selected)}}/>}
      {page==='Health'&&<HealthPage health={health} systemHealth={systemHealth} station={selected}/>} 
      {page==='Administración'&&me.role==='ADMIN'&&<AdminPage users={users} me={me} request={request} onRole={async(id,role)=>{await request(`/users/${id}/role`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({role})});setUsers(await request("/users"));}} onDelete={async(id)=>{await request(`/users/${id}`,{method:"DELETE"});setUsers(old=>old.filter(u=>u.id!==id));}}/>} 
    </main>
  </div>
}

function Login({onLogin}){
  const [email,setEmail]=useState(''), [password,setPassword]=useState(''), [invitation,setInvitation]=useState(''), [code,setCode]=useState('');
  const [register,setRegister]=useState(false), [challenge,setChallenge]=useState(null), [show,setShow]=useState(false), [error,setError]=useState(''), [busy,setBusy]=useState(false);
  function reset(){setChallenge(null);setCode('');setPassword('');setError('')}
  async function submit(e){e.preventDefault();setBusy(true);setError('');try{
    const path=challenge?'/auth/mfa/verify':register?'/auth/register':'/auth/login';
    const body=challenge?{challenge:challenge.challenge,code}:register?{email,password,invitation}:{email,password};
    const r=await fetch(API+path,{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const j=await r.json();if(!r.ok)throw new Error(register && r.status===409?'No se pudo registrar la cuenta. Si ya tienes una cuenta, inicia sesión.':typeof j.detail==='string'?j.detail:'Verifica los datos ingresados.');
    if(j.access_token)onLogin(j.access_token);else {setChallenge(j);setPassword('');setInvitation('')}
  }catch(e){setError(e.message)}finally{setBusy(false)}}
  return <div className="loginPage premiumLogin"><div className="loginVisual"><div className="weatherGlow"/><div className="orbitDecor"><div className="orbitRing"/><div className="orbitRing second"/><div className="weatherOrb"><CloudSun size={92}/></div><div className="floatTile tileA"><Thermometer/>Temperatura</div><div className="floatTile tileB"><Droplets/>Humedad</div><div className="floatTile tileC"><Gauge/>Presión</div></div><div className="loginBrand"><CloudSun/><b>SkySense</b><span>Monitoreo meteorológico inteligente</span></div><div className="loginCopy"><span className="eyebrow">SKYSENSE + SKYNODE / IOT</span><h1>El clima, más cerca.</h1><p>Telemetría, históricos y alertas de tu estación meteorológica en una plataforma segura.</p><div className="loginFeatures"><span><Radio/> Telemetría</span><span><MapPinned/> GPS</span><span><ShieldCheck/> MFA</span></div></div></div>
    <div className="loginPanel"><form className="loginForm premiumForm" onSubmit={submit}><div className="mobileBrand"><CloudSun/><b>SkySense</b></div><div className="authIcon"><ShieldCheck size={27}/></div><span className="eyebrow">ACCESO SEGURO · {challenge?'PASO 2 DE 2':'PASO 1 DE 2'}</span><h2>{challenge?(challenge.setup_required?'Activa tu MFA':'Verifica tu identidad'):register?'Crea tu cuenta':'Bienvenido'}</h2><p>{challenge?(challenge.setup_required?'Escanea el QR con tu aplicación de autenticación.':'Ingresa el código de seis dígitos de tu autenticador.'):register?'Regístrate con una invitación autorizada.':'Ingresa a tu plataforma meteorológica.'}</p>
    {challenge?<>{challenge.setup_required&&<div className="qrBox"><img src={challenge.qr} alt="QR privado de configuración MFA"/><p>En Google Authenticator o Microsoft Authenticator, agrega una cuenta y escanea este QR. Luego introduce los seis dígitos.</p><details><summary>Clave de configuración manual</summary><code>{challenge.manual_key}</code></details></div>}<label>Código de autenticación<input className="totpInput" value={code} onChange={e=>setCode(e.target.value.replace(/[^0-9]/g,'').slice(0,6))} inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required autoFocus placeholder="000000"/></label></>:<><label>Correo electrónico<input value={email} onChange={e=>setEmail(e.target.value)} type="email" autoComplete="username" required/></label><label>Contraseña<div className="passwordField"><input value={password} onChange={e=>setPassword(e.target.value)} type={show?'text':'password'} autoComplete={register?'new-password':'current-password'} minLength={register?12:8} required/><button type="button" aria-label="Mostrar u ocultar contraseña" onClick={()=>setShow(!show)}><Eye size={18}/></button></div></label>{register&&<label>Código de invitación<input type="password" value={invitation} onChange={e=>setInvitation(e.target.value)} required/><small>Solicita este código al administrador. Después se generará tu QR personal de MFA.</small></label>}</>}
    {error&&<div className="loginError" role="alert">{error}</div>}<button className="primaryBtn" disabled={busy}>{busy?'Validando…':challenge?'Verificar código':register?'Crear cuenta':'Continuar'}</button><button type="button" className="authSecondary" disabled={busy} onClick={()=>{if(challenge)reset();else{setRegister(!register);reset()}}}>{challenge?'Volver al inicio':register?'Ya tengo cuenta':'Crear una cuenta'}</button><small className="authFoot"><ShieldCheck size={14}/> Autenticación de dos factores</small></form></div></div>
}

function Sidebar({role,allowed,page,setPage,onLogout}){
  return <aside className="sidebar"><div className="logo"><div className="logoIcon"><CloudSun/></div><div><b>SkySense</b><span>Weather Intelligence</span></div></div><nav>{allowed.map(name=>{const Icon=NAV_ICONS[name];return <button key={name} className={page===name?'active':''} onClick={()=>setPage(name)}><Icon size={20}/><span>{name}</span></button>})}</nav><div className="sideFoot"><div className="roleBadge"><ShieldCheck size={18}/><div><small>Perfil actual</small><b>{ROLE_LABELS[role]||role}</b></div></div><button className="logout" onClick={onLogout}><LogOut size={18}/>Cerrar sesión</button></div></aside>
}

function Topbar({me,station,stations,setStation,loading,onRefresh,systemHealth,refreshSeconds,changeRefresh}){
  return <header className="topbar"><div><span className="eyebrow">PLATAFORMA METEOROLÓGICA</span><h1>SkySense Dashboard</h1><p>Monitoreo meteorológico · actualización automática cada {refreshSeconds} s</p></div><div className="topActions"><label className="stationSelect"><Radio size={18}/><span><small>Estación</small><select value={station} onChange={e=>setStation(e.target.value)}>{stations.map(s=><option key={s.id} value={s.station_code}>{s.station_code}</option>)}</select></span><ChevronDown size={16}/></label><label className="stationSelect" title="Frecuencia de actualización"><Settings size={18}/><span><small>Actualizar cada</small><select aria-label="Frecuencia de actualización" value={refreshSeconds} onChange={e=>changeRefresh(Number(e.target.value))}>{[5,10,15,30,60,120].map(n=><option key={n} value={n}>{n} s</option>)}</select></span></label><button className="refreshBtn" onClick={onRefresh} title="Actualizar"><RefreshCw size={20} className={loading?'spin':''}/></button><div className={`systemPill ${systemHealth?.status==='ok'?'ok':'bad'}`}><span></span>{systemHealth?.status==='ok'?'Sistema operativo':'Revisar sistema'}</div><div className="profile"><UserCircle/><div><b>{me.email.split('@')[0]}</b><span>{ROLE_LABELS[me.role]||me.role}</span></div></div></div></header>
}

function Dashboard({station,latest,history,alerts,health,activeAlerts,stations}){
  const chart=history.map(x=>({...x,label:formatHour(x.timestamp_utc)}));
  const age=latest?Math.round(latest.age_seconds):null;
  return <>
    
    <section className="kpis five"><Kpi icon={Radio} tone="blue" title="Estaciones activas" value={stations.filter(s=>s.status==='ONLINE').length} note={`de ${stations.length} registradas`}/><Kpi icon={AlertTriangle} tone="orange" title="Alertas activas" value={activeAlerts.length} note={activeAlerts.length?'requieren revisión':'sin novedades'}/><Kpi icon={Activity} tone="cyan" title="Último dato" value={age!=null?`${age} s`:'Sin datos'} note="edad de la telemetría"/><Kpi icon={ShieldCheck} tone="green" title="Calidad" value={latest?.quality||'-'} note="quality flag"/><Kpi icon={CheckCircle2} tone="green" title="Estado health" value={health?'Operativo':'Sin health'} note={health?'último reporte recibido':'pendiente de reporte'}/></section>
    <section className="stationHero panel"><div className="stationHeroTitle"><div><div className="stationIcon"><Radio/></div><div><span className="eyebrow">ESTACIÓN SELECCIONADA</span><h2>{station?.station_code||'SKY-001'} <span className="onlineBadge" style={station?.status==='ONLINE'?{}:{background:'#edf0f4',color:'#526273'}}>● {station?.status||'OFFLINE'}</span></h2><p>{station?.name==='SkyNode prototipo'?'SkyNode 001':(station?.name||'Estación meteorológica SkySense')}</p></div></div><div className="weatherScene"><CloudSun/><span>{station?.status==='ONLINE'?'Monitoreo activo':'Sin conexión'}</span></div></div><div className="metricGrid"><Metric icon={Thermometer} tone="coral" title="Temperatura" value={latest?.temperature_c} unit="°C"/><Metric icon={Droplets} tone="blue" title="Humedad" value={latest?.humidity_pct} unit="%"/><Metric icon={Gauge} tone="purple" title="Presión" value={latest?.pressure_hpa} unit="hPa"/><Metric icon={Wind} tone="cyan" title="Viento (sin sensor)" value={latest?.wind_speed_ms} unit="m/s"/><Metric icon={Wind} tone="blue" title="Dirección (sin sensor)" value={latest?.wind_direction_deg} unit="°"/><Metric icon={CloudSun} tone="green" title="Altitud de densidad estimada" value={latest?.density_altitude_ft} unit="ft"/></div></section>
    <section className="chartsGrid"><ChartPanel title="Temperatura y humedad" subtitle="Últimas lecturas"><ResponsiveContainer width="100%" height={250}><LineChart data={chart}><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="label"/><YAxis yAxisId="left"/><YAxis yAxisId="right" orientation="right"/><Tooltip/><Line yAxisId="left" type="monotone" dataKey="temperature_c" name="Temperatura °C" stroke="#fb6b55" strokeWidth={3} dot={false}/><Line yAxisId="right" type="monotone" dataKey="humidity_pct" name="Humedad %" stroke="#2d8cff" strokeWidth={3} dot={false}/></LineChart></ResponsiveContainer></ChartPanel><ChartPanel title="Presión atmosférica" subtitle="Últimas lecturas"><ResponsiveContainer width="100%" height={250}><BarChart data={chart}><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="label"/><YAxis/><Tooltip/><Bar dataKey="pressure_hpa" name="Presión hPa" fill="#24c7df" radius={[7,7,0,0]}/></BarChart></ResponsiveContainer></ChartPanel></section>
    <section className="bottomGrid"><AlertsCard alerts={alerts}/><HealthCard health={health}/><MapCard station={station} latest={latest}/></section><p className="dataNotice">Datos no certificados para decisiones aeronáuticas.</p>
  </>
}

function Kpi({icon:Icon,tone,title,value,note}){return <div className={`kpi ${tone}`}><div className="kpiIcon"><Icon/></div><div><span>{title}</span><b>{value}</b><small>{note}</small></div><div className="wave"></div></div>}
function Metric({icon:Icon,tone,title,value,unit}){return <div className={`metric ${tone}`}><div className="metricIcon"><Icon/></div><span>{title}</span><b>{value??'-'} <small>{unit}</small></b><div className="metricWave"></div></div>}
function ChartPanel({title,subtitle,children}){return <div className="panel chartPanel"><div className="panelHeading"><div><h3>{title}</h3><span>{subtitle}</span></div></div>{children}</div>}
function AlertsCard({alerts}){return <div className="panel alertsCard"><div className="panelHeading"><div><h3><Bell size={20}/> Alertas recientes</h3><span>Eventos detectados por reglas</span></div></div>{alerts.length?alerts.slice(0,4).map(a=><div className={`alertItem ${a.severity?.toLowerCase()}`} key={a.id}><div className="alertIco"><AlertTriangle/></div><div><b>{a.station} · {a.rule}</b><span>{a.severity} · {formatDate(a.started_at)}</span></div><strong>{a.value}</strong></div>):<Empty text="No hay alertas registradas"/>}</div>}
function HealthCard({health}){return <div className="panel healthCard"><div className="panelHeading"><div><h3><Activity size={20}/> Health del sistema</h3><span>Estado técnico de la estación</span></div></div><HealthRow label="API" value="Operativo" ok/><HealthRow label="MQTT" value="Configurado" ok/><HealthRow label="Batería" value={health?.battery_pct!=null?`${health.battery_pct}%`:'Sin dato'} ok={health?.battery_pct==null||health.battery_pct>25}/><HealthRow label="Señal RSSI" value={health?.rssi_dbm!=null?`${health.rssi_dbm} dBm`:'Sin dato'} ok={health?.rssi_dbm==null||health.rssi_dbm>-95}/><HealthRow label="Firmware" value={health?.firmware||'Sin dato'} ok/></div>}
function HealthRow({label,value,ok}){return <div className="healthRow"><span>{label}</span><b className={ok?'good':'warn'}><i></i>{value}</b></div>}
function MapCard({station,latest}){if(station?.latitude==null||station?.longitude==null)return <div className="panel mapCard"><h3>Ubicación GPS</h3><p>Sin posición GPS recibida.</p></div>;const lat=station.latitude,lon=station.longitude;return <div className="panel mapCard"><div className="panelHeading"><div><h3><MapPinned size={20}/> Ubicación de la estación</h3><span>OpenStreetMap + Leaflet · última posición recibida</span>{latest?.quality==='SUSPECT'&&<span>Telemetría no validada: puede ser una simulación.</span>}</div></div><p>Latitud: {lat.toFixed(5)} · Longitud: {lon.toFixed(5)}</p><div className="mapWrap"><MapContainer key={`${lat}-${lon}`} center={[lat,lon]} zoom={12} scrollWheelZoom={false}><TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"/><Marker position={[lat,lon]} icon={markerIcon}><Popup><b>{station?.station_code}</b><br/>{station?.name}<br/>{lat.toFixed(5)}, {lon.toFixed(5)}</Popup></Marker></MapContainer></div></div>}

function StationSetup({onCreate,stations}){
  const [open,setOpen]=useState(false),[code,setCode]=useState(''),[name,setName]=useState(''),[saved,setSaved]=useState(null),[busy,setBusy]=useState(false),[err,setErr]=useState('');
  function download(node){
    const content=`# SkyNode - configuración HTTPS de producción\nSTATION_ID=${node.station_code}\nSKYNODE_API_BASE=https://skysense.sigi-e.com/api/v1\nINGEST_API_KEY=REEMPLAZAR_CON_CLAVE_PRIVADA\nSKYNODE_SERIAL=/dev/serial0\nSKYNODE_BAUDIOS=19200\nSKYNODE_SIN_A7=0\nSKYNODE_INTERVALO=10\nSKYNODE_INTERVALO_HEALTH=60\n`;
    const url=URL.createObjectURL(new Blob([content],{type:'text/plain'}));const a=document.createElement('a');a.href=url;a.download='skynode.env';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  async function submit(e){e.preventDefault();setBusy(true);setErr('');try{setSaved(await onCreate({station_code:code,name}));}catch(e){setErr(e.message)}finally{setBusy(false)}}
  return <div className="panel nodeSetup"><div className="nodeSetupHeader"><div><h3>Configurar SkyNode</h3><p>Registra estaciones y prepara su conexión HTTPS.</p></div><button className="nodePrimary" onClick={()=>{setOpen(!open);setSaved(null);setErr('');setCode('');setName('')}}>{open?'Cerrar':'＋ Nuevo SkyNode'}</button></div>{open&&(!saved?<form className="nodeForm" onSubmit={submit}><label>Código de estación<input required maxLength={50} placeholder="SKY-002" value={code} onChange={e=>setCode(e.target.value.toUpperCase())}/></label><label>Nombre<input required maxLength={120} placeholder="Estación norte" value={name} onChange={e=>setName(e.target.value)}/></label><button className="nodePrimary" disabled={busy}>{busy?'Guardando…':'Registrar estación'}</button></form>:<div className="nodeResult"><b>{saved.station_code} registrada · OFFLINE</b><p>Descarga la configuración, completa la clave privada de ingesta en la Raspberry y reinicia su servicio.</p><button className="nodePrimary" onClick={()=>download(saved)}>Descargar configuración</button></div>)}{err&&<p role="alert" className="errorBanner">{err}</p>}<details><summary>Descargar configuración de una estación existente</summary><div className="nodeDownloads">{stations.map(node=><button key={node.id} onClick={()=>download(node)}>{node.station_code} · Descargar</button>)}</div></details></div>
}
function StationsPage({stations,selected,setSelected,canCreate,onCreate}){return <Page title="Estaciones" subtitle="Inventario y ubicación de nodos SkyNode">{canCreate&&<StationSetup onCreate={onCreate} stations={stations}/>}<div className="stationsLayout"><div className="panel stationList">{stations.map(s=><button key={s.id} className={s.station_code===selected?'selected':''} onClick={()=>setSelected(s.station_code)}><div className="stationDot"><Radio/></div><div><b>{s.station_code}</b><span>{s.name==='SkyNode prototipo'?'SkyNode 001':s.name}</span><small>{s.latitude?.toFixed?.(4)}, {s.longitude?.toFixed?.(4)} · FW {s.firmware||'-'}</small></div><em>{s.status}</em></button>)}</div><div className="panel fullMap"><MapContainer center={[4.67,-74.08]} zoom={11} scrollWheelZoom={true}><TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"/>{stations.filter(s=>s.latitude&&s.longitude).map(s=><Marker key={s.id} position={[s.latitude,s.longitude]} icon={markerIcon}><Popup><b>{s.station_code}</b><br/>{s.name}<br/>{s.status}</Popup></Marker>)}</MapContainer></div></div></Page>}
function HistoryPage({history,station}){const chart=[...history].map(x=>({...x,label:formatHour(x.timestamp_utc)}));return <Page title="Históricos" subtitle={`Series meteorológicas de ${station}`}><div className="chartsGrid"><ChartPanel title="Temperatura" subtitle="Evolución temporal"><ResponsiveContainer width="100%" height={300}><AreaChart data={chart}><defs><linearGradient id="temp" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#fb6b55" stopOpacity={.35}/><stop offset="95%" stopColor="#fb6b55" stopOpacity={0}/></linearGradient></defs><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="label"/><YAxis/><Tooltip/><Area type="monotone" dataKey="temperature_c" stroke="#fb6b55" fill="url(#temp)" strokeWidth={3}/></AreaChart></ResponsiveContainer></ChartPanel><ChartPanel title="Presión atmosférica" subtitle="Evolución temporal"><ResponsiveContainer width="100%" height={300}><LineChart data={chart}><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="label"/><YAxis domain={['dataMin - 2','dataMax + 2']}/><Tooltip/><Line type="monotone" dataKey="pressure_hpa" stroke="#7d66e8" strokeWidth={3} dot={false}/></LineChart></ResponsiveContainer></ChartPanel></div><div className="panel dataTable"><table><thead><tr><th>Fecha</th><th>Temp.</th><th>Humedad</th><th>Presión</th><th>Viento</th><th>Dirección</th><th>Calidad</th></tr></thead><tbody>{[...history].reverse().map((x,i)=><tr key={i}><td>{formatDate(x.timestamp_utc)}</td><td>{x.temperature_c??'-'} °C</td><td>{x.humidity_pct??'-'} %</td><td>{x.pressure_hpa??'-'} hPa</td><td>{x.wind_speed_ms??'-'} m/s</td><td>{x.wind_direction_deg??'-'}°</td><td><span className="qualityBadge">{x.quality}</span></td></tr>)}</tbody></table></div></Page>}
function AlertsPage({alerts,role,onClose}){return <Page title="Alertas" subtitle="Seguimiento de condiciones fuera de umbral"><div className="panel dataTable"><table><thead><tr><th>Estación</th><th>Regla</th><th>Severidad</th><th>Valor</th><th>Inicio</th><th>Estado</th><th></th></tr></thead><tbody>{alerts.map(a=><tr key={a.id}><td><b>{a.station}</b></td><td>{a.rule}</td><td><span className={`severity ${a.severity?.toLowerCase()}`}>{a.severity}</span></td><td>{a.value}</td><td>{formatDate(a.started_at)}</td><td>{a.status}</td><td>{a.status==='ACTIVE'&&['ADMIN','OPERATOR'].includes(role)&&<button className="smallBtn" onClick={()=>onClose(a.id)}>Cerrar</button>}</td></tr>)}</tbody></table>{!alerts.length&&<Empty text="No hay alertas"/>}</div></Page>}
function HealthPage({health,systemHealth,station}){return <Page title="Health" subtitle={`Estado técnico de ${station}`}><section className="kpis"><Kpi icon={Server} tone="green" title="API" value={systemHealth?.status==='ok'?'Operativa':'Sin respuesta'} note="health check"/><Kpi icon={Database} tone="blue" title="Firmware" value={health?.firmware||'-'} note="versión del SkyNode"/><Kpi icon={Activity} tone="cyan" title="Batería" value={health?.battery_pct!=null?`${health.battery_pct}%`:'-'} note="último reporte"/><Kpi icon={Radio} tone="purple" title="RSSI" value={health?.rssi_dbm!=null?`${health.rssi_dbm} dBm`:'-'} note="nivel de señal"/></section><div className="panel healthDetail"><h3>Detalle de salud</h3><div className="healthCards"><HealthDetail icon={Clock3} title="Uptime" value={health?.uptime_s!=null?formatDuration(health.uptime_s):'Sin dato'}/><HealthDetail icon={Activity} title="Memoria" value={health?.memory_pct!=null?`${health.memory_pct}%`:'Sin dato'}/><HealthDetail icon={RefreshCw} title="Reinicios" value={health?.reboots??'Sin dato'}/><HealthDetail icon={Clock3} title="Último health" value={health?.timestamp_utc?formatDate(health.timestamp_utc):'Sin dato'}/></div></div></Page>}
function HealthDetail({icon:Icon,title,value}){return <div><Icon/><span>{title}</span><b>{value}</b></div>}
function InvitationPanel({request}) {
  const [status,setStatus]=useState(null), [manual,setManual]=useState(''), [issued,setIssued]=useState(''), [busy,setBusy]=useState(false), [notice,setNotice]=useState('');
  useEffect(()=>{let live=true;request('/admin/invitation').then(x=>{if(live)setStatus(x)}).catch(e=>{if(live)setNotice(e.message)});return()=>{live=false}},[]);
  async function rotate(mode){
    if(busy)return;
    if(mode==='manual'&&(manual.length<16||manual.length>128||/\s/.test(manual))){setNotice('Usa entre 16 y 128 caracteres sin espacios.');return;}
    if(!window.confirm(mode==='closed'?'¿Cerrar el registro de nuevas cuentas?':'¿Cambiar el código? El código anterior dejará de funcionar.'))return;
    setBusy(true);setNotice('');setIssued('');
    try{const result=await request('/admin/invitation',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,...(mode==='manual'?{code:manual}:{})})});setStatus(result);setIssued(result.code||'');setManual('');setNotice(result.enabled?'Código actualizado. Guárdalo antes de salir.':'Registro cerrado.');}catch(e){setNotice(e.message)}finally{setBusy(false)}
  }
  async function copy(){try{await navigator.clipboard.writeText(issued);setNotice('Código copiado. Compártelo únicamente con personas autorizadas.')}catch{setNotice('No se pudo copiar automáticamente; selecciona el código y cópialo.')}}
  return <section className="panel invitationPanel"><div className="panelHeading"><div><h3><ShieldCheck size={20}/> Código de invitación</h3><span>Controla quién puede registrar una nueva cuenta.</span></div><span className={'adminState '+(status?.enabled?'isActive':'')}>{status===null?'Sin verificar':status.enabled?'Registro abierto':'Registro cerrado'}</span></div>
    <p>Al cambiar el código, el anterior deja de funcionar. Las cuentas existentes conservan su acceso.</p>
    <label className="invitationLabel">Código personalizado<input type="password" autoComplete="new-password" value={manual} onChange={e=>setManual(e.target.value)} minLength={16} maxLength={128} placeholder="Mínimo 16 caracteres" disabled={busy}/></label>
    <div className="invitationActions"><button type="button" className="smallBtn" disabled={busy||!status||!manual} onClick={()=>rotate('manual')}>Guardar código</button><button type="button" className="smallBtn" disabled={busy||!status} onClick={()=>rotate('random')}>Generar aleatorio</button><button type="button" className="adminDeleteBtn" disabled={busy||!status||!status.enabled} onClick={()=>rotate('closed')}>Cerrar registro</button></div>
    {issued&&<div className="invitationResult"><b>Nuevo código (solo se muestra ahora)</b><input aria-label="Nuevo código de invitación" readOnly value={issued}/><button type="button" className="smallBtn" onClick={copy}>Copiar código</button><button type="button" className="smallBtn" onClick={()=>setIssued('')}>Ocultar</button></div>}
    {status?.updated_at&&<small>Último cambio: {formatDate(status.updated_at)}</small>}{notice&&<p role="status" className="adminNotice">{notice}</p>}
  </section>
}
function AdminPage({users,me,onRole,onDelete,request}) {
  const [busy,setBusy]=useState(null); const [notice,setNotice]=useState("");
  async function change(u,role){
    if(role===u.role||!window.confirm(`¿Cambiar el rol de ${u.email} a ${ROLE_LABELS[role]}?`))return;
    setBusy(u.id);setNotice("");try{await onRole(u.id,role);setNotice("Rol actualizado.")}catch(e){setNotice(e.message)}finally{setBusy(null)}
  }
  async function remove(u){
    if(busy!==null||!window.confirm(`¿Eliminar la cuenta de ${u.email}? Perderá el acceso. Esta acción no se puede revertir desde el panel.`))return;
    setBusy(u.id);setNotice("");try{await onDelete(u.id);setNotice("Usuario eliminado.")}catch(e){setNotice(e.message)}finally{setBusy(null)}
  }
  return <Page title="Administración" subtitle="Usuarios y roles de acceso">
    <InvitationPanel request={request}/>
    <div className="adminCards adminModern"><div className="panel"><div className="panelHeading"><div><h3><Users size={20}/> Usuarios registrados</h3><span>Gestiona los permisos de acceso</span></div></div>
      {notice&&<p role="status" className="adminNotice">{notice}</p>}
      <div className="userGrid">{users.map(u=><div className="adminUser" key={u.id}>
        <div className="adminIdentity"><div className="adminAvatar"><UserCircle size={26}/></div><div className="adminIdentityText"><b>{u.email}</b><div className="adminBadges"><span className={'adminRole role-'+u.role}>{ROLE_LABELS[u.role]||u.role}</span><span className={'adminState '+(u.status==='ACTIVE'?'isActive':'')}>{u.status==='ACTIVE'?'Activo':u.status}</span></div></div></div>
        {u.id!==me.id?<label className="adminRoleField"><span>Cambiar rol</span><span className="adminSelectWrap"><select aria-label={`Rol de ${u.email}`} disabled={busy!==null} value={u.role} onChange={e=>change(u,e.target.value)}>{Object.entries(ROLE_LABELS).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select><ChevronDown size={16}/></span></label>:<span className="adminSelf"><ShieldCheck size={16}/> Tu cuenta</span>}
        {u.id!==me.id&&<button type="button" className="adminDeleteBtn" disabled={busy!==null} onClick={()=>remove(u)}>Eliminar usuario</button>}
      </div>)}</div></div><div className="panel rolesPanel"><h3><ShieldCheck size={20}/> Matriz de acceso</h3><RoleLine role="Administrador" items="Todos los módulos, usuarios, reglas y configuración"/><RoleLine role="Operador" items="Resumen, estaciones, históricos y alertas"/><RoleLine role="Mantenimiento" items="Resumen, estaciones y health"/><RoleLine role="Consulta" items="Resumen, estaciones e históricos"/></div></div></Page>
}
function RoleLine({role,items}){return <div className="roleLine"><b>{role}</b><span>{items}</span></div>}
function Page({title,subtitle,children}){return <><div className="pageTitle"><h2>{title}</h2><p>{subtitle}</p></div>{children}</>}
function Empty({text}){return <div className="empty"><CloudSun/><b>{text}</b><span>La información aparecerá aquí cuando esté disponible.</span></div>}
function formatHour(v){try{return new Date(v).toLocaleTimeString('es-CO',{hour:'2-digit',minute:'2-digit',second:'2-digit'})}catch{return ''}}
function formatDate(v){try{return new Date(v).toLocaleString('es-CO')}catch{return v||'-'}}
function formatDuration(sec){const h=Math.floor(sec/3600),m=Math.floor((sec%3600)/60);return `${h} h ${m} min`}

createRoot(document.getElementById('root')).render(<App/>);
