"use strict";
const $ = s => document.querySelector(s);
const frame=$("iframe"), toggle=$("#toggle"), main=$("main"), message=$("#message");
let state, pending, busy=false;
function notice(text=""){message.hidden=!text;message.textContent=text}
async function request(path,opts){
  const res=await fetch("./"+path,opts);
  if(!res.ok){
    const text=await res.text();
    throw Error(text.startsWith("<")?"Bitte Home Assistant neu öffnen.":text.slice(0,2000));
  }
  return res;
}
function view(id){
  notice();
  const preview=id!==state.active;
  main.hidden=true;
  frame.hidden=false;
  frame.src="./v/"+id+"/";
  toggle.hidden=false;
  toggle.textContent="Versionen";
  $("#badge").textContent=(preview?"Vorschau ":"Aktiv ")+"V"+id;
}
function manage(){
  notice();
  frame.hidden=true;
  main.hidden=false;
  toggle.hidden=!state.active;
  toggle.textContent="Zur Website";
  $("#badge").textContent=state.active?"Aktiv V"+state.active:"";
  $("#github-import").hidden=!state.github_configured;
  $("#github-hint").textContent=state.github_configured
    ?"Lädt das konfigurierte Release-ZIP, prüft es und aktiviert es. Frühere Fassungen bleiben erhalten."
    :"Optional: GitHub-Zugang unter Einstellungen → Apps → HA Webserver → Konfiguration einrichten.";
  $("#github-error").hidden=true;
  if(state.markdown){
    const time=state.last_sync?new Date(state.last_sync).toLocaleString("de-DE"):"noch nie";
    $("#github-hint").textContent="Git-Markdown · "+(state.paused?"Automatik pausiert":"Automatik aktiv")+
      " · Letzter erfolgreicher Abgleich: "+time;
    if(state.last_error){
      $("#github-error").hidden=false;
      $("#github-error").textContent=state.last_error;
    }
    $("#github-import").textContent=state.paused?"Jetzt synchronisieren und Automatik fortsetzen":"Jetzt synchronisieren";
  }
  $("section").replaceChildren();
  const size=n=>(n/1048576).toLocaleString("de-DE",{maximumFractionDigits:2})+" MiB";
  $("#count").textContent=state.versions.length?
    state.versions.length+" gespeichert · "+size(state.versions.reduce((n,v)=>n+v.size,0)):"Noch keine Version gespeichert.";
  for(const v of state.versions){
    const row=document.createElement("article");
    const active=v.id===state.active;
    if(active)row.className="active";
    const text=document.createElement("div");
    const title=document.createElement("strong");
    title.textContent="V"+v.id+(active?" · Aktiv":"");
    const info=document.createElement("small");
    info.textContent=new Date(v.date).toLocaleString("de-DE",{dateStyle:"medium",timeStyle:"short"})+" · "+size(v.size);
    if(v.commit)info.textContent+=" · Git "+v.commit;
    text.append(title,info);
    const open=document.createElement("button");
    open.textContent=active?"Öffnen":"Vorschau";
    open.onclick=()=>view(v.id);
    const link=document.createElement("a");
    link.href="./v/"+v.id+"/export.zip";
    link.download="website-v"+v.id+".zip";
    link.textContent="ZIP laden";
    row.append(text,open);
    if(!v.commit)row.append(link);
    if(!active){
      const restore=document.createElement("button");
      restore.textContent="Wiederherstellen";
      restore.onclick=()=>confirmAction("restore",v.id,"Wiederherstellen",
        "V"+v.id+" wird die aktive Website. V"+state.active+" bleibt im Archiv."+
        (state.markdown?" Die Automatik pausiert bis zum manuellen Abgleich.":""));
      const remove=document.createElement("button");
      remove.textContent="Löschen";
      remove.onclick=()=>confirmAction("delete",v.id,"Löschen",
        "V"+v.id+" und die gespeicherten Dateien werden endgültig gelöscht.");
      row.append(restore,remove);
    }
    $("section").append(row);
  }
}
function confirmAction(action,id,label,question){
  pending=action+"/"+id;
  $("#dialog-title").textContent="Version "+label.toLowerCase()+"?";
  $("#question").textContent=question;
  $("#confirm").textContent=label;
  $("dialog").showModal();
}
async function refresh(keepList=false){
  state=await (await request("state")).json();
  if(state.active && !keepList)view(state.active);else manage();
}
async function change(path,file){
  if(busy)return;
  busy=true;
  document.querySelectorAll("button").forEach(b=>b.disabled=true);
  notice(path==="github-import"?"GitHub-Version wird geladen und geprüft …":file?"ZIP wird geprüft …":"Version wird geprüft …");
  try{
    const response=await request(path,{method:"POST",headers:{"X-HA-Webserver":state.token,"Content-Type":"application/zip"},body:file});
    $("form").reset();
    const result=await response.text();
    await refresh(path.startsWith("delete/") || (path==="github-import" && result==="Website ist bereits aktuell."));
    if(path==="github-import")notice(result);
  }catch(e){notice(e.message)}
  finally{busy=false;document.querySelectorAll("button").forEach(b=>b.disabled=false)}
}
toggle.onclick=()=>refresh(main.hidden).catch(e=>notice(e.message));
$("form").onsubmit=e=>{
  e.preventDefault();
  const file=$("#file").files[0];
  if(!file || file.size>64*1024*1024)return notice("Bitte eine ZIP-Datei bis 64 MiB wählen.");
  change("upload",file);
};
$("#github-import").onclick=()=>change("github-import");
$("#cancel").onclick=()=>$("dialog").close();
$("#confirm").onclick=()=>{$("dialog").close();change(pending)};
refresh().catch(e=>notice(e.message));
