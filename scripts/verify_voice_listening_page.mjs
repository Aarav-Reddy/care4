// Explicit local Chrome test. Open only the generated synthetic listening artifact.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {mkdtemp,realpath,rm,stat} from "node:fs/promises";
import path from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {fileURLToPath,pathToFileURL} from "node:url";

const root=fileURLToPath(new URL("../",import.meta.url));
const chrome="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const temp=path.join(root,".care4/tmp");

async function accentPlayback() {
  const player = document.querySelector("audio");
  const recordings = [];
  for (const button of document.querySelectorAll("button[data-file]")) {
    const playing = new Promise((resolve, reject) => {
      const deadline = setTimeout(() => reject(Error("Could not play " + button.dataset.file)), 8000);
      player.addEventListener("playing", () => {clearTimeout(deadline); resolve();}, {once:true});
    });
    button.click();
    await playing;
    if (new URL(player.currentSrc).pathname.split("/").at(-1) !== button.dataset.file) throw Error("Wrong recording");
    recordings.push({file:button.dataset.file, seconds:player.duration});
    player.pause();
  }
  return recordings;
}

function browserTest(caseIndex){
  return (async()=>{
    const select=document.getElementById("speaker"), sentence=document.getElementById("sentence");
    const player=document.getElementById("player"), status=document.getElementById("status");
    async function until(check,reason){
      const end=performance.now()+4500;
      do{
        if(check()) return;
        await new Promise(resolve=>setTimeout(resolve,12));
      }while(performance.now()<end);
      throw Error(reason);
    }
    function change(control,value){
      control.value=String(value);
      control.dispatchEvent(new Event("change"));
      if(!player.paused||player.hasAttribute("src")) throw Error("Selection retained previous playback");
    }
    let played=0,ended=0,replayed=0,aliases=0;
    const arms=[];
    const row=study.cases[caseIndex];
    change(select,row.speaker);
    change(sentence,row.text);
    const buttons=[...document.querySelectorAll("#versions button")];
    if(buttons.length!==row.versions.length) throw Error("Wrong number of version controls");
    for(const [index,version] of row.versions.entries()){
      const button=buttons[index];
      if(button.dataset.arm!==version.arm||!button.getAttribute("aria-label").includes(version.label)) throw Error("Wrong version label");
      button.click();
      await until(()=>!player.paused&&player.currentTime>0.015&&status.textContent.startsWith("Playing"),"No decoded playback for "+version.arm);
      if(version.audioFrom){
        const original=row.versions.find(other=>other.arm===version.audioFrom);
        if(!original?.audio||original.pcm16!==version.pcm16||original.frames!==version.frames||
          player.getAttribute("src")!=="data:audio/wav;base64,"+original.audio) throw Error("Playback did not use the checked original");
        aliases++;
      }
      if(Math.abs(player.duration-version.frames/24000)>1/24000) throw Error("Wrong decoded duration");
      if(button.getAttribute("aria-pressed")!=="true") throw Error("Missing selection state");
      played++;
      arms.push(version.arm);
      player.currentTime=player.duration-0.035;
      await until(()=>player.ended&&status.textContent.startsWith("Finished"),"Wrong clip boundary");
      ended++;
      button.click();
      if(player.currentTime>0.01) throw Error("Replay did not seek to the start for "+version.arm);
      await until(()=>!player.paused&&player.currentTime>0.01&&player.currentTime<player.duration-0.035,
        "Replay failed for "+version.arm+" on case "+row.speaker+"/"+row.text);
      replayed++;
    }
    player.pause();
    return {caseCount:study.cases.length,played,ended,replayed,aliases,arms};
  })();
}

async function main(){
  const [mode,stage,...extras]=process.argv.slice(2);
  assert.equal(mode,"--offline-chrome");
  assert.ok(extras.length===0 && [undefined,"--word-checked","--bounded","--accent"].includes(stage));
  const accent = stage === "--accent";
  const artifact = path.join(root, ".care4/voice-evaluation", accent ? "accent-transfer/listen.html" : "voice-comparison.html");
  assert.equal(await realpath(temp),temp);
  assert.equal(await realpath(artifact),artifact);
  const profile=await mkdtemp(path.join(temp,"offline-listening-"));
  const proc=spawn(chrome,[
    "--headless=new","--disable-background-networking","--disable-component-update","--disable-sync","--disable-breakpad",
    "--disable-crash-reporter","--disable-extensions","--disable-default-apps","--no-first-run","--no-default-browser-check",
    "--password-store=basic","--use-mock-keychain","--disable-features=MediaRouter,OptimizationHints,Translate",
    "--host-resolver-rules=MAP * ~NOTFOUND","--autoplay-policy=no-user-gesture-required","--mute-audio","--remote-debugging-pipe",
    "--user-data-dir="+path.join(profile,"profile"),"--disk-cache-dir="+path.join(profile,"cache"),
    "--crash-dumps-dir="+path.join(profile,"crash"),"about:blank"
  ],{stdio:["ignore","ignore","pipe","pipe","pipe"],env:{TMPDIR:profile,LANG:"en_US.UTF-8",PATH:"/usr/bin:/bin"}});
  const exit=once(proc,"close").catch(()=>{});
  const pending=new Map();
  let messageId=0,buffer="",externalRequests=0,chromeErrors="";
  function stopPending(){
    const reason=chromeErrors.trim().split("\n")[0]||proc.signalCode||proc.exitCode||"no diagnostic";
    for(const callback of pending.values()) callback({error:{message:"Chrome closed ("+reason+")"}});
    pending.clear();
  }
  proc.stderr.setEncoding("utf8").on("data",chunk=>{chromeErrors=(chromeErrors+chunk).slice(0,1024);});
  proc.on("error",stopPending);
  proc.on("close",stopPending);
  proc.stdio[3].on("error",stopPending);
  proc.stdio[4].setEncoding("utf8").on("data",chunk=>{
    buffer+=chunk;
    let end;
    while((end=buffer.indexOf("\0"))>=0){
      const message=JSON.parse(buffer.slice(0,end));
      buffer=buffer.slice(end+1);
      if(message.method==="Network.requestWillBeSent"&&/^https?:/u.test(message.params.request.url)) externalRequests++;
      if(pending.has(message.id)){
        pending.get(message.id)(message);
        pending.delete(message.id);
      }
    }
  });
  function rpc(method,params={},sessionId){
    return new Promise((resolve,reject)=>{
      const id=++messageId;
      const timer=setTimeout(()=>{pending.delete(id);reject(Error("Timed out at "+method));},120000);
      pending.set(id,msg=>{
        clearTimeout(timer);
        if(msg.error) reject(Error(method+" failed: "+msg.error.message));
        else resolve(msg.result);
      });
      proc.stdio[3].write(JSON.stringify({id,method,params,sessionId})+"\0");
    });
  }
  try{
    const {targetId}=await rpc("Target.createTarget",{url:"about:blank"});
    const {sessionId}=await rpc("Target.attachToTarget",{targetId,flatten:true});
    await rpc("Network.enable",{},sessionId);
    await rpc("Network.emulateNetworkConditions",{offline:true,latency:0,downloadThroughput:0,uploadThroughput:0},sessionId);
    await rpc("Page.navigate",{url:pathToFileURL(artifact).href},sessionId);
    const end=Date.now()+10000;
    let ready=false;
    while(!ready&&Date.now()<end){
      const selector = accent ? "button[data-file]" : "#versions button";
      const probe=await rpc("Runtime.evaluate",{expression:`document.querySelectorAll('${selector}').length>0`,returnByValue:true},sessionId);
      ready=probe.result.value;
      if(!ready) await delay(50);
    }
    assert.ok(ready,"Offline page did not initialize");
    if (accent) {
      const check = await rpc("Runtime.evaluate", {expression:`(${accentPlayback})()`, returnByValue:true, awaitPromise:true, userGesture:true}, sessionId);
      if (check.exceptionDetails) throw Error(check.exceptionDetails.exception?.description || "Accent playback failed");
      const recordings = check.result.value;
      assert.ok(recordings.length >= 8 && recordings.length <= 40);
      assert.equal(new Set(recordings.map(r => r.file)).size, recordings.length);
      for (const {file, seconds} of recordings) {
        assert.match(file, /^(control|indian|nigerian|hong-kong)-(reference|qwen-two|qwen-six|openvoice-two|openvoice-six)-[01]\.wav$/u);
        const size = (await stat(path.join(path.dirname(artifact), file))).size;
        assert.ok(Math.abs(seconds - (size - 44) / 48000) < 0.001);
      }
      assert.equal(externalRequests, 0);
      console.log(JSON.stringify({played:recordings.length, externalRequests, offline:true}));
      return;
    }
    const result={cases:0,played:0,ended:0,replayed:0,aliases:0,counts:{}};
    for(let i=0;i<16;i++){
      const check=await rpc("Runtime.evaluate",{expression:`(${browserTest})(${i})`,returnByValue:true,awaitPromise:true,userGesture:true},sessionId);
      if(check.exceptionDetails) throw Error(`Case ${i}: `+(check.exceptionDetails.exception?.description||"Playback check failed"));
      const row=check.result.value;
      assert.equal(row.caseCount,16);
      result.cases++;
      for(const field of ["played","ended","replayed","aliases"]) result[field]+=row[field];
      for(const arm of row.arms) result.counts[arm]=(result.counts[arm]||0)+1;
    }
    assert.equal(result.cases,16);
    assert.equal(result.counts.reference,16);
    assert.equal(result.counts.two,16);
    assert.equal(result.counts.candidate,16);
    if(stage){
      const arms=["qwentwo","qwen","ctxtwo","ctxsix","repairtwo","repairsix"];
      if(stage==="--bounded") arms.push("boundedtwo","boundedsix");
      assert.equal(result.played,16*(3+arms.length));
      for(const arm of arms) assert.equal(result.counts[arm],16);
      assert.ok(result.aliases>=16);
    }
    assert.equal(result.ended,result.played);
    assert.equal(result.replayed,result.played);
    assert.equal(externalRequests,0);
    console.log(JSON.stringify({...result,externalRequests,offline:true}));
  }finally{
    proc.kill("SIGTERM");
    await Promise.race([exit,delay(1500)]);
    if(proc.exitCode===null && proc.signalCode===null) proc.kill("SIGKILL");
    await exit;
    assert.equal(await realpath(profile),profile);
    assert.match(path.basename(profile),/^offline-listening-[A-Za-z0-9]{6}$/u);
    await rm(profile,{recursive:true,force:true});
  }
}
main().catch(e=>{console.error(e.message);process.exitCode=1;});
