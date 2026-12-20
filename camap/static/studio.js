"use strict";
const el=id=>document.getElementById(id);
const labels={accepted:"Đã duyệt tại máy",await_review:"Chờ kiểm tra",owner_review:"Chờ chủ dự án duyệt",ready:"Sẵn sàng",pending:"Đang chờ",running:"Đang chạy",closed:"Đã xong",blocked:"Bị chặn",unknown:"Chưa đủ bằng chứng",paused:"Tạm dừng",wait_disk:"Chờ dung lượng",wait_ram:"Chờ RAM",wait_model:"Chờ model",wait_idle:"Chờ máy rảnh",claimed:"Đã nhận",revoked:"Đã thu hồi",needs_audio_and_text_review:"Cần kiểm tiếng và chữ"};
const operations={brief:"Giao mục tiêu",index:"Đọc clip",search:"Tìm hình",inspect:"Xem dải hình",voice:"Tạo giọng",preview:"Dựng nháp",export:"Xuất video",direct:"Chọn hướng",choose:"Chọn bản thắng",audit:"Đối chiếu tiếng và chữ",measure:"Giải mã video",listen:"Nghe bằng Whisper",observe:"Kiểm tra hình",research:"Nghiên cứu"};
const issueLabels={caption_uncertain:"Chưa đọc chắc chữ",transcript_uncertain:"Cần đối chiếu lời đọc",uncertain_action:"Chưa rõ động tác",action_mismatch:"Lời và hình lệch nhau",word_action:"Hình không khớp",unresolved:"Chưa đủ bằng chứng hình",missing_visual_check:"Thiếu kiểm tra hình",shifted_voice:"Lời lệch mốc",held:"Tạm giữ",blocked:"Chặn xuất"};
const roles={Director:["Đạo diễn","Qwen 35B · Hebrus"],Editor:["Dựng phim","SigLIP 2 · Qwen 4B · VieNeu"],Critic:["Kiểm định","Whisper · Vision · Qwen 4B"],Researcher:["Nghiên cứu","Thống kê · Qwen 4B"]};
let dataset=[],selected=location.hash.slice(1),lastView=null,chosen=null,busy=false,polling=false;
const token=document.querySelector('meta[name="ca-map"]').content;
const txt=(tag,s,cls)=>{const x=document.createElement(tag);x.textContent=s;if(cls)x.className=cls;return x};
const add=(parent,...children)=>{parent.append(...children);return parent};
const state=s=>labels[s]||s;
const fmt=x=>Number(x).toLocaleString("vi-VN",{maximumFractionDigits:2});
const pnow=()=>dataset.find(x=>x.id===selected);
const activeTab=p=>p?.preview.find(v=>v.url===(chosen||p.view));
const currentCuts=p=>activeTab(p)?.timeline||p?.timeline||[];
const bar=(name,value)=>add(txt("div","","bar"),txt("span",name),txt("b",value));
let timer;
function notify(s){clearTimeout(timer);el("notice").textContent=s;el("notice").hidden=false;timer=setTimeout(()=>el("notice").hidden=true,4600)}
async function api(url,body){
 const res=await fetch(url,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Ca-Map":token},body:JSON.stringify(body)});
 if(!res.ok){const data=await res.json().catch(()=>({}));throw new Error(data.error||"Không thể thực hiện yêu cầu")}
 return res.json();
}
function go(id){selected=id;chosen=null;location.hash=id;draw()}
function jump(s){if(el("movie").getAttribute("src")){el("movie").currentTime=s;el("movie").play().catch(()=>{})}}
function highlight(){
 const tm=el("movie").currentTime,clips=currentCuts(pnow());
 let now="";
 Array.from(el("cuts").children).forEach((node,i)=>{const c=clips[i];const on=c&&tm>=c.start&&tm<c.end;node.classList.toggle("on",!!on);if(on)now=fmt(c.start)+" – "+fmt(c.end)+" giây　·　"+c.name});
 el("caption").textContent=now||(clips.length?"Chọn một đoạn để xem từ mốc đó.":"Chưa có mốc dựng.");
}
function draw(){
 const p=pnow(); el("count").textContent=dataset.length;
 el("list").replaceChildren(...dataset.map(x=>{
  const button=add(txt("button","","item"+(selected===x.id?" selected":"")),txt("strong",x.name),txt("small",state(x.status)+"　·　"+x.seconds+" giây"));
  button.onclick=()=>go(x.id);return button;
 }));
 el("pause").hidden=!p;el("revise").hidden=!p?.editable;
 if(!p){el("title").textContent="Tạo dự án đầu tiên";el("movie").hidden=true;el("state").hidden=true;return}
 el("kind").textContent=({production:"Dự án",replay:"Dựng lại · thứ tự cảnh cũ",shadow:"Kiểm tra độc lập"})[p.mode]+"　 /　 V"+p.rev;
 el("title").textContent=p.name;el("pause").textContent=p.status==="paused"?"Tiếp tục":"Tạm dừng";
 const url=chosen||p.view;
 el("movie").hidden=!url;el("empty").hidden=!!url;el("open").hidden=!url;
 if(url!==lastView){const v=el("movie");v.pause();v.removeAttribute("src");if(url)v.src=url+"#t=0.15";v.load();lastView=url}
 if(url)el("open").href=url;
 const tab=activeTab(p);
 el("check").hidden=!tab?.check||p.status==="paused";
 el("accept").hidden=!p.master||url!==p.view||p.status==="accepted";
 el("edit").hidden=!tab;
 el("compare").hidden=!tab||p.mode!=="production"||!tab.timeline.length;
 if(tab)el("edit").href="/api/project/"+p.id+"/edit/"+tab.id;
 el("state").hidden=false;el("state").textContent=state(p.status);el("state").className="pill"+(["running","owner_review"].includes(p.status)?" good":"");
 el("goal").textContent=p.goal;
 el("stats").replaceChildren(bar("Tác vụ xong",p.tasks.filter(t=>t.state==="closed").length+" / "+p.tasks.filter(t=>!t.superseded).length),bar("Tệp phụ đã ghi",fmt(p.aux/1048576)+" MiB"),bar("Nguồn trong bản này",tab?.timeline?.length?new Set(tab.timeline.map(c=>c.source).filter(Boolean)).size+" / "+p.assets:"—"),bar("Bản xuất",p.master?"Đã kiểm":"Chưa duyệt"));
 let warnings=[...p.issues,...(activeTab(p)?.issues||[])].map(i=>{const code=i.code||i.reason;let s=(issueLabels[code]||code);if(i.frame!=null&&i.code!=="transcript_uncertain")s+=" · "+fmt(i.frame/30)+" s";if(i.cue)s+=" · "+fmt(i.cue.start)+"–"+fmt(i.cue.end)+" s · "+i.cue.text;if(i.line)s+=" · "+({hook:"câu mở",spread:"thao tác",cta:"câu kết"}[i.line]||i.line);if(i.detail)s+=" · "+i.detail;const at=i.cue?.start??(i.frame!=null?i.frame/30:null);
 if(at!=null&&url&&code!=="transcript_uncertain"){const bt=txt("button","▶  "+s,"jumpIssue");bt.onclick=()=>jump(Math.max(0,at-.25));return bt}
 return txt("p",s)});
 let waiting=p.tasks.find(t=>t.role!=="Researcher"&&t.state.startsWith("wait_")&&t.reason);
 if(tab?.verdict==="blocked")warnings.unshift(txt("p",tab.is_export?"Bản 1080p này bị chặn. Chỉ dùng để đối chiếu, không thể duyệt.":"Bản nháp này bị chặn. Mở phần so với cảnh gốc để xem bằng chứng."));
 if(waiting)warnings.unshift(txt("p",waiting.reason));
 el("issues").replaceChildren(...(warnings.length?warnings:[txt("p",p.master?"Đã qua các bước kiểm của hệ thống.":"Chưa có kết luận cho bản giao.")]));
 el("versions").replaceChildren(...(p.preview.length>1||p.master?[...p.preview,...(p.master?[{url:p.view,master:true}]:[])].map((v,i)=>{let bt=txt("button",v.master?"Bản giao":v.is_export?(v.verdict==="blocked"?"1080p · Bị chặn":"Kiểm bản 1080p"):(v.branch==="main"?"Nháp":"Bản "+v.branch)+" · "+p.preview.slice(0,i+1).filter(x=>x.branch===v.branch).length);bt.setAttribute("aria-pressed",v.url===url);bt.onclick=()=>{chosen=v.url;draw()};return bt}):[]));
 el("duration").textContent=p.seconds+" giây　/　9∶16";
 el("cuts").replaceChildren(...currentCuts(p).map(c=>{const bt=txt("button",c.name);bt.style.flexGrow=c.end-c.start;bt.style.flexBasis="0";bt.title=fmt(c.start)+" s · "+c.name+(c.visual&&c.visual!==c.name?" · "+c.visual:"");bt.onclick=()=>jump(c.start);return bt}));
 highlight();
 el("roles").replaceChildren(...Object.entries(roles).map(([role,[name,model]])=>{
  const node=txt("div","","agent");const detail=txt("div","");
  const active=p.tasks.find(t=>t.role===role&&t.state==="running");
  const waiting=p.tasks.find(t=>t.role===role&&t.state.startsWith("wait_"));
  add(detail,add(txt("div","","bar"),txt("h3",name),txt("span",active?"Đang chạy":waiting?state(waiting.state):p.roles[role]?state(p.roles[role]):"Chưa nhận")),txt("p",model));
  return add(node,txt("i",role[0]),detail)
 }));
 el("log").replaceChildren(...p.findings.map(r=>txt("p",r.detail)),...p.tasks.slice(-10).reverse().map(t=>add(txt("p",""),txt("strong",(operations[t.op]||t.op)+(t.branch==="main"?"":" · "+t.branch)),txt("span","　"+(t.superseded?"Đã thử lại":state(t.state))))));
 el("research").hidden=p.mode==="shadow"||!Object.keys(p.stats).length||p.tasks.some(t=>t.op==="research"||!["blocked","closed","revoked"].includes(t.state));
}
async function poll(){
 if(polling)return;polling=true;
 try{
  const d=await api("/api/projects");dataset=d.items;busy=d.busy;
  if(!pnow())selected=(dataset.find(x=>x.preview.length)||dataset[0])?.id;
  el("machine").replaceChildren(txt("span",d.pressure===1?"RAM khả dụng "+fmt(d.ram)+" GiB":"Áp lực RAM","dot"+(d.pressure===1?"":" warn")),txt("span","SSD trống "+d.disk+" GiB"));
  const lab=d.tests,review=txt("a","Phòng chấm độc lập ↗");review.href="/evaluate";review.target="_blank";review.rel="noopener";
  const info=[txt("p","Đã đăng ký "+lab.products+" đề · "+lab.runs+" lượt"),txt("p",lab.active+" đang làm　·　"+lab.waiting+" chờ RAM"),txt("p",lab.voting+" bản đã khóa để chấm"),review];
  for(const s of lab.studies){const link=txt("a","So mù · "+s.pairs+" cặp ↗");link.href="/study/"+s.skill;link.target="_blank";link.rel="noopener";info.push(link)}
  el("studies").replaceChildren(...info);
  el("running").textContent=busy?"Đang xử lý lần lượt. Mỗi lần chỉ một tác vụ nặng.":d.error||"Chọn cách chạy. Các model sẽ lần lượt dùng máy.";
  el("start").hidden=el("idle").hidden=busy;el("stop").hidden=!busy;draw()
 }catch(e){notify(e.message)}finally{polling=false}
}
async function post(path,data={}){try{await api(path,data);await poll()}catch(e){notify(e.message)}}
el("check").onclick=()=>{
 const p=pnow(),tab=activeTab(p);
 if(!tab?.check)return;
 const note=prompt("Chỉ xác nhận khi đã xem, nghe và đối chiếu đủ các mục chưa rõ. Ghi điều bạn xác nhận trên đúng bản này. Bấm Hủy nếu còn nghi ngờ.");
 if(note)post("/api/project/"+p.id+"/confirm",{rev:p.rev,task:tab.id,hash:tab.hash,check:tab.check,note})
};
el("accept").onclick=()=>{
 const p=pnow();
 if(p.master&&confirm("Duyệt bản giao này trên máy? Video sẽ chỉ được lưu cục bộ."))post("/api/project/"+p.id+"/accept",{rev:p.rev,hash:p.master_hash})
};
let compareBase="",compareStart=0,reading=0;
const spanTime=pair=>pair.map(fmt).join("–")+" s";
async function compareCut(){
 const seq=++reading,url=compareBase+el("whichCut").value;
 el("sheets").hidden=true;el("evidenceNote").textContent="Đang kiểm tra dấu tệp…";
 try{
  const d=await api(url);
  if(seq!==reading)return;
  compareStart=d.preview[0];
  el("sourceLabel").textContent="Editor · Nguồn "+spanTime(d.source)+"　/　"+d.editor;
  el("previewLabel").textContent=(d.box?"Critic · Vùng hình chính của MP4 ":"Critic · MP4 ")+spanTime(d.preview)+"　/　"+d.critic;
  el("sourceId").textContent="Tệp "+d.asset+"　·　Cảnh "+d.shot.slice(0,8);
  const imgs=[el("sourceSheet"),el("previewSheet")];
  imgs[0].src=url+"/source";imgs[1].src=url+"/preview";
  el("alignedRow").hidden=!d.matched;
  if(d.matched){
   el("alignedLabel").textContent="Nguồn trùng thời gian kiểm · "+spanTime(d.aligned)+"　/　Chưa chèn chữ";
   el("alignedSheet").src=url+"/aligned";imgs.push(el("alignedSheet"));
  }
  await Promise.all(imgs.map(i=>i.decode()));
  if(seq!==reading)return;
  el("evidenceNote").textContent="Phần kiểm trên MP4 tương ứng "+spanTime(d.aligned)+" của clip gốc. Mỗi hàng lấy sáu hình trong khoảng ghi phía trên.";
  el("sheets").hidden=false;
 }catch(e){if(seq===reading)el("evidenceNote").textContent=e.message}
}
el("compare").onclick=()=>{
 const p=pnow(),t=activeTab(p);if(!t)return;
 el("movie").pause();
 const f=t.issues.find(i=>["word_action","uncertain_action"].includes(i.code));
 const at=f?f.frame/30:el("movie").currentTime;
 const ix=t.timeline.findIndex(c=>c.start<=at&&c.end>at);
 compareBase="/api/project/"+p.id+"/compare/"+t.id+"/";
 el("whichCut").replaceChildren(...t.timeline.map((c,i)=>{
  const opt=txt("option",(i+1)+"　·　"+spanTime([c.start,c.end])+"　·　"+c.name);opt.value=i;return opt
 }));
 el("whichCut").value=String(Math.max(ix,0));
 el("evidence").showModal();compareCut()
};
el("whichCut").onchange=compareCut;
el("evidence").onclose=()=>{reading++};
el("viewCut").onclick=()=>{el("evidence").close();jump(compareStart)};
el("closeEvidence").onclick=()=>el("evidence").close();
el("refresh").onclick=poll;
el("pause").onclick=()=>post("/api/project/"+selected+"/"+(pnow().status==="paused"?"resume":"pause"),{rev:pnow().rev});
el("research").onclick=()=>post("/api/project/"+selected+"/research",{rev:pnow().rev});
for(const [id,mode] of [["start","foreground"],["idle","background"],["stop","stop"]])el(id).onclick=()=>post("/api/queue/"+mode);
let draft;
el("revise").onclick=()=>{
 const p=pnow();if(!p?.editable)return;
 draft={id:p.id,rev:p.rev};el("revGoal").value=p.goal;el("revVoice").value=p.editable.voice||"";
 el("copyLines").replaceChildren(...p.editable.lines.map((line,i)=>{
  const input=txt("input","");input.value=line.text;input.maxLength=96;input.required=true;input.dataset.line=line.id;
  return add(txt("label",({hook:"Câu mở",name:"Tên sản phẩm",cta:"Lời mời cuối"}[line.id]||"Câu "+(i+1))),input)
 }));
 el("revError").textContent="";el("changes").showModal()
};
el("cancelRevise").onclick=()=>el("changes").close();
el("reviseForm").onsubmit=async e=>{
 e.preventDefault();const submit=e.target.querySelector('[type="submit"]');submit.disabled=true;
 const lines=Object.fromEntries(Array.from(el("copyLines").querySelectorAll("input"),node=>[node.dataset.line,node.value]));
 const changes={goal:el("revGoal").value,voice:el("revVoice").value||null,lines};
 try{await api("/api/project/"+draft.id+"/revise",{rev:draft.rev,changes});chosen=null;el("changes").close();await poll();notify("Đã lưu phiên bản mới")}
 catch(error){el("revError").textContent=error.message}finally{submit.disabled=false}
};
el("new").onclick=()=>{el("error").textContent="";el("dialog").showModal()};
el("close").onclick=()=>el("dialog").close();
el("pick").onclick=async()=>{try{const d=await api("/api/pick",{});if(d.folder)el("folder").value=d.folder}catch(e){el("error").textContent=e.message}};
el("domain").onchange=()=>{
 const d=el("domain").value,form=el("create").elements;
 form.hook.value=d==="skin"?"Một giọt serum trông thế nào?":d==="auto"?"Tuyết phủ kín xe?":"";
 form.demo.value=d==="skin"?"Tán nhẹ trên da":d==="auto"?"Trải tấm phủ lên kính":"";
 el("custom").hidden=d!=="other";form.namedItem("action").required=d==="other"
};
el("create").onsubmit=async evt=>{
 evt.preventDefault();const f=Object.fromEntries(new FormData(evt.target)),domain=f.domain;
 const [hook,demo,name,end,ordered]=domain==="skin"?[["B","C","G"],["A"],["E","F"],["E","F","C","G"],[["B","A","E"]]]:domain==="auto"?[["A","E","F"],["B"],["C","F"],["C","D","F"],[]]:[["A","B","C"],["C"],["A","B"],["A","B","D"],[]];
 const data={sources:[f.folder],picture_check:true,sequence:{min_sources:Number(f.mix),forward:f.forward==="yes"},domain,product:f.product,goal:f.goal,seconds:Number(f.seconds),voice:f.voice||null,ordered,lines:[
 {id:"hook",text:f.hook,actions:hook},{id:"show",text:f.demo,actions:demo},{id:"name",text:f.product,actions:name},{id:"cta",text:f.cta,actions:end}]};
 if(domain==="other")data.classes={A:"the product in a clear full view",B:"a close-up of the product details",C:f.action,D:"the product with its packaging"};
 const submit=evt.target.querySelector('[type="submit"]');submit.disabled=true;
 try{const d=await api("/api/create",data);selected=d.id;chosen=null;location.hash=d.id;el("dialog").close();await poll()}catch(e){el("error").textContent=e.message}finally{submit.disabled=false}
};
el("movie").ontimeupdate=highlight;
poll();setInterval(()=>{if(!document.hidden&&!el("dialog").open&&!el("changes").open&&!el("evidence").open)poll()},6500);
