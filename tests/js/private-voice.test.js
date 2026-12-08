const {test} = require("node:test");
const assert = require("node:assert/strict");
const {EventEmitter} = require("node:events");
const {privateVoicePage} = require("../../static/js/private-voice.js");

function page({permission, secondReading, slowEnroll, missingConverter, reference, arms, delayPair, trialEnabled} = {}) {
  class Element extends EventEmitter {
    constructor() { super(); this.children = []; this.value = ""; this.hidden = false; this.dataset = {}; }
    addEventListener(...args) { this.on(...args); }
    append(x) { this.children.push(x); }
    replaceChildren() { this.children = []; }
    focus() {}
  }
  const nodes = new Map();
  function el(id) { if (!nodes.has(id)) nodes.set(id,new Element()); return nodes.get(id); }
  el("practice").dataset = {endpoint:"/my-voice/api/enroll/",worklet:"/static/js/candidate-pcm-worklet.js",
    modelTrial:trialEnabled ? "1" : "0"};
  el("practice").querySelector = () => ({value:"csrf"});
  const win = new Element();
  const doc = new Element();
  doc.getElementById = id => el(id.replace(/^voice-/,""));
  doc.createElement = () => new Element();
  win.location = {origin:"http://127.0.0.1:8000"};
  win.setTimeout = win.setInterval = () => Symbol();
  win.clearTimeout = win.clearInterval = () => {};
  let captured = 0;
  let stopped = 0;
  let playback = 0;
  let port;
  const track = new Element();
  track.stop = () => { stopped++; };
  const live = {getTracks:() => [track],getAudioTracks:() => [track]};
  win.navigator = {mediaDevices:{getUserMedia:() => { captured++; return permission || Promise.resolve(live); }}};
  win.AudioContext = class {
    constructor() { this.sampleRate=48000; this.audioWorklet={addModule:async url=>assert.equal(url,el("practice").dataset.worklet)}; }
    async resume() {}
    async close() {}
    createMediaStreamSource() { return {connect(){}, disconnect(){}}; }
    createBuffer() { return {copyToChannel(){},getChannelData(){return new Float32Array(12);}}; }
    createBufferSource() { return {connect(){},disconnect(){},stop(){},start(){playback++;}}; }
  };
  win.AudioWorkletNode = class {
    constructor(ctx,name,options) {
      assert.equal(options.processorOptions.maxSeconds,6);
      this.port=port={close(){},postMessage(){}};
    }
    connect() {}
    disconnect() {}
  };
  const requests=[];
  const returnedAudio=[];
  let takes=0, total=2;
  win.fetch = async (path,init) => {
    assert.ok(path.startsWith("/my-voice/api/"));
    assert.equal(init.mode,"same-origin");
    assert.equal(init.headers["X-CSRFToken"],"csrf");
    const action=path.split("/").at(-2);
    requests.push({action, key:init.headers["X-Care4-Voice-Tab"], body:init.body});
    if (action==="enroll" && slowEnroll) await slowEnroll;
    if (action==="enroll" && missingConverter && !init.body.endsWith(":analysis")) {
      return {ok:false,status:503,json:async()=>({code:"converter_unavailable"})};
    }
    if (action==="reading" && ++takes===2 && secondReading) await secondReading;
    let info={};
    if (action==="enroll") {
      total=init.body.startsWith("v3:") ? 2 : 6;
      info={key:"private-test-key",lifetime:300,prompt:"First sentence.",reading:1,total};
    }
    if (action==="reading" && takes<total) info={prompt:takes===1 ? "Second sentence." : "An extra sentence.",reading:takes+1,total};
    if (action==="reading" && takes===total) info={canPlay:true,...(total===6 ? {enrollment:{submitted:6,verified:5,used:5}} : {}),analysis:{reason:"Both readings matched.",reference:reference || {status:"match",readings:2,label:"Synthetic reference",reason:"The two readings agreed."},features:[{label:"Final R",decision:"r_present",words:[{word:"more",decision:"r_present"}]}]}};
    if (info.enrollment && arms) {
      info.comparison=arms;
      info.canPlay=arms.two || arms.six;
      if (!arms.six) info.enrollment={submitted:6,used:0,verified:2};
    }
    if (action==="compare") {
      const two=arms.two ? 80 : 0, six=arms.six ? 96 : 0;
      const packet=new ArrayBuffer(8+4*(two+six));
      const sizes=new DataView(packet);
      sizes.setUint32(0,4*two); sizes.setUint32(4,4*six);
      const payload=new Float32Array(packet,8);
      payload.fill(0.5,0,two); payload.fill(0.75,two);
      returnedAudio.push(payload);
      return {ok:true,status:200,arrayBuffer:async()=>{if(delayPair)await delayPair;return packet;}};
    }
    return {ok:true,status:200,json:async()=>info,arrayBuffer:async()=>new Float32Array(80).buffer};
  };
  privateVoicePage(doc,win);
  const tick=()=>new Promise(resolve=>setImmediate(resolve));
  function choose(...names) {
    for (const n of names) { el(n).checked=true; el(n).emit("change"); }
    el("begin").emit("click");
  }
  async function read() {
    el("record").emit("click");
    await tick();
    const pcm=new Float32Array(8000).fill(0.12);
    port.onmessage({data:pcm});
    await tick();
    assert.ok(pcm.every(x=>x===0));
  }
  return {el,doc,win,requests,returnedAudio,choose,read,tick,live,captured:()=>captured,stopped:()=>stopped,playback:()=>playback};
}

test("two explicit readings unlock pronunciation feedback and newly entered speech",async()=>{
  const h=page();
  h.choose("analysis","self");
  await h.tick();
  assert.equal(h.requests.length,0);
  h.choose("grant","synthesis");
  await h.tick();
  assert.equal(h.requests[0].body,"v3:adult-self:both");
  assert.equal(h.captured(),0);
  await h.read();
  assert.equal(h.el("prompt").textContent,"Second sentence.");
  await h.read();
  assert.equal(h.captured(),2);
  assert.equal(h.stopped(),2);
  assert.match(h.el("reference").textContent,/16 English accent reference groups.*closest acoustic match was “Synthetic reference”/);
  assert.match(h.el("features").children[1].textContent,/more \(final R present\)/);
  h.el("text").value="Bring the blue blanket tomorrow.";
  h.el("text").emit("input");
  h.el("play").emit("click");
  await h.tick();
  assert.equal(h.requests.at(-1).body,"Bring the blue blanket tomorrow.");
  assert.equal(h.requests.at(-1).key,"private-test-key");
  assert.equal(h.playback(),1);
  h.el("withdraw").emit("click");
  assert.equal(h.requests.at(-1).action,"withdraw");
  assert.equal(h.el("text").value,"");
  assert.equal(h.el("reference").textContent,"");
  assert.equal(h.el("features").children.length,0);
});

test("a hidden page cancels late microphone access and ends the private session",async()=>{
  let allow;
  const permission=new Promise(r=>{allow=r;});
  const h=page({permission});
  h.choose("self","synthesis","grant"); await h.tick();
  h.el("record").emit("click"); await h.tick();
  h.doc.hidden=true; h.doc.emit("visibilitychange");
  allow(h.live); await h.tick();
  assert.equal(h.stopped(),1);
  assert.equal(h.requests.at(-1).action,"withdraw");
  assert.equal(h.el("reading").hidden,true);
  assert.equal(h.requests.filter(r=>r.action==="reading").length,0);
});

test("closing during enrollment revokes a late session grant",async()=>{
  let grant;
  const slowEnroll=new Promise(r=>{grant=r;});
  const h=page({slowEnroll});
  h.choose("self","synthesis","grant"); await h.tick();
  h.win.emit("pagehide");
  grant(); await h.tick();
  assert.equal(h.requests.at(-1).action,"withdraw");
  assert.equal(h.requests.at(-1).key,"private-test-key");
  assert.equal(h.el("reading").hidden,true);
});

test("results arriving after withdrawal cannot restore speech or the typed sentence",async()=>{
  let finish;
  const secondReading=new Promise(r=>{finish=r;});
  const h=page({secondReading});
  h.choose("self","synthesis","grant"); await h.tick();
  await h.read(); await h.read();
  h.el("withdraw").emit("click");
  finish(); await h.tick();
  assert.equal(h.el("playback").hidden,true);
  assert.equal(h.el("record").disabled,true);
  assert.equal(h.el("features").children.length,0);
});


test("missing cloning weights leave the microphone off and let the speaker select analysis",async()=>{
  const h=page({missingConverter:true});
  h.choose("self","analysis","synthesis","grant");
  await h.tick();
  assert.equal(h.captured(),0);
  assert.match(h.el("status").textContent,/OpenVoice V2 or its Python runtime is missing/);
  assert.equal(h.el("synthesis").checked,false);
  h.el("begin").emit("click");
  await h.tick();
  assert.equal(h.requests.at(-1).body,"v3:adult-self:analysis");
  assert.equal(h.el("record").disabled,false);
});


test("uncertain and unavailable whole-reading comparisons display the reason without a label",async()=>{
  for (const [status,expected] of [["uncertain","No clear reference group match."],["unavailable","Whole-reading comparison unavailable."]]) {
    const reference={status,readings:1,reason:"Only one reading passed.",label:"Unexpected label"};
    const h=page({reference});
    h.choose("self","analysis","grant"); await h.tick();
    await h.read(); await h.read();
    assert.ok(h.el("reference").textContent.startsWith(expected+" Only one reading passed."));
    assert.ok(!h.el("reference").textContent.includes("Unexpected label"));
    if (status==="unavailable") assert.match(h.el("reference").textContent,/check the local CommonAccent/);
  }
});

test("extended permission requires imitation and every recording needs another start",async()=>{
  const h=page();
  assert.equal(h.el("extended").disabled,true);
  h.choose("self","analysis","synthesis","extended","grant");
  await h.tick();
  assert.equal(h.requests[0].body,"v4:adult-self:extended-both");
  for(let i=1;i<=6;i++) {
    assert.equal(h.el("progress").textContent,"Reading "+i+" of 6");
    assert.equal(h.captured(),i-1);
    await h.read();
  }
  assert.equal(h.captured(),6);
  assert.equal(h.stopped(),6);
  assert.equal(h.el("enrollment").textContent,"Care4 used 5 of 6 readings for your voice.");
  h.el("withdraw").emit("click");
  assert.equal(h.el("enrollment").textContent,"");
  assert.equal(h.el("extended").checked,false);
});

test("removing imitation consent clears an earlier extended enrollment selection",async()=>{
  const h=page();
  h.choose("self","analysis","synthesis","extended");
  h.el("synthesis").checked=false;
  h.el("synthesis").emit("change");
  assert.equal(h.el("extended").checked,false);
  assert.equal(h.el("extended").disabled,true);
  h.choose("grant");
  await h.tick();
  assert.equal(h.requests[0].body,"v3:adult-self:analysis");
});

async function comparePage(options) {
  const h=page(options);
  assert.equal(h.el("compare").disabled,true);
  h.choose("self","synthesis","extended","compare",...(options.chooseTrial ? ["trial"] : []),"grant");
  await h.tick();
  assert.equal(h.requests[0].body,options.chooseTrial ? "v6:adult-self:trial-compare-synthesis" : "v5:adult-self:compare-synthesis");
  for (let i=0;i<6;i++) await h.read();
  h.el("text").value="I would like more time.";
  h.el("text").emit("input");
  h.el("play").emit("click");
  await h.tick();
  return h;
}

test("comparison generates one sentence once, replays both versions and clears on edit",async()=>{
  const h=await comparePage({arms:{two:true,six:true}});
  assert.equal(h.el("versions").hidden,false);
  assert.equal(h.el("play").disabled,true);
  assert.deepEqual(h.requests.filter(r=>r.action==="compare").map(r=>r.body),["I would like more time."]);
  for (const arm of ["two","six","two"]) {
    h.el("play-"+arm).emit("click"); await h.tick();
    assert.match(h.el("status").textContent,new RegExp(arm+"-reading"));
  }
  assert.equal(h.playback(),3);
  assert.equal(h.requests.filter(r=>r.action==="play").length,0);
  h.el("text").value="I can wait.";
  h.el("text").emit("input");
  assert.equal(h.el("versions").hidden,true);
  assert.ok(h.returnedAudio[0].every(x=>x===0));
});

test("a single fitted comparison arm remains playable and the page identifies it",async()=>{
  for (const arm of ["two","six"]) {
    const other=arm==="two" ? "six" : "two";
    const h=await comparePage({arms:{[arm]:true,[other]:false}});
    assert.match(h.el("enrollment").textContent,new RegExp("Only the "+arm+"-reading voice is available"));
    assert.equal(h.el("play-"+other).disabled,true);
    h.el("play-"+arm).emit("click"); await h.tick();
    assert.equal(h.playback(),1);
    h.el("withdraw").emit("click");
    assert.equal(h.el("versions").hidden,true);
    assert.ok(h.returnedAudio[0].every(x=>x===0));
  }
});

test("withdrawal clears both clips when a comparison arrives late",async()=>{
  let done;
  const delayPair=new Promise(resolve=>{done=resolve;});
  const h=await comparePage({arms:{two:true,six:true},delayPair});
  h.el("withdraw").emit("click");
  done(); await h.tick();
  assert.equal(h.el("playback").hidden,true);
  assert.ok(h.returnedAudio[0].every(x=>x===0));
});

test("an enabled model trial requires a separate unchecked choice and clearly labels the experimental clip",async()=>{
  const normal=await comparePage({trialEnabled:true, arms:{two:true,six:true}});
  assert.notEqual(normal.el("trial").checked,true);
  assert.ok(!String(normal.el("play-six").textContent).includes("experimental"));
  const h=await comparePage({trialEnabled:true,chooseTrial:true,arms:{two:true,six:true,experimentalSix:true}});
  assert.match(h.el("play-six").textContent,/experimental six-reading voice/);
  h.el("play-six").emit("click"); await h.tick();
  assert.match(h.el("status").textContent,/experimental six-reading AI voice/);
  h.el("withdraw").emit("click");
  assert.equal(h.el("trial").checked,false);
  const mismatched=await comparePage({trialEnabled:true,chooseTrial:true,arms:{two:true,six:true}});
  assert.equal(mismatched.el("playback").hidden,true);
  assert.equal(mismatched.requests.filter(r=>r.action==="compare").length,0);
});
