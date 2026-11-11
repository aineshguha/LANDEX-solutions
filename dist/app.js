const menu = document.querySelector('.menu-toggle');
const nav = document.querySelector('#navigation');
function closeMenu({restoreFocus=false}={}){menu.setAttribute('aria-expanded','false');nav.classList.remove('is-open');menu.setAttribute('aria-label','Open navigation');if(restoreFocus)menu.focus()}
menu.addEventListener('click',()=>{const open=menu.getAttribute('aria-expanded')!=='true';menu.setAttribute('aria-expanded',String(open));menu.setAttribute('aria-label',open?'Close navigation':'Open navigation');nav.classList.toggle('is-open',open)});
nav.querySelectorAll('a').forEach(a=>a.addEventListener('click',closeMenu));
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&menu.getAttribute('aria-expanded')==='true')closeMenu({restoreFocus:true})});
const goals={
  build:{eyebrow:'NEXT STEP / SYSTEM INTEGRATION',title:'One robot.<br>One connected workflow.',description:'Connect camera-based detection, autonomous approach, SO-101 grasping, and deposit into an onboard basket. Develop selective collection that leaves uncertain or potentially hazardous objects alone.',steps:[['DETECT','See ordinary litter'],['APPROACH','Navigate to the object'],['COLLECT','Grasp and deposit']]},
  test:{eyebrow:'NEXT STEP / CONTROLLED TESTING',title:'Learn from the ground up.',description:'Evaluate the robot on pavement, grass, and sand, in varied lighting. Measure collection success, time per pickup, navigation reliability, and energy use before making performance claims.',steps:[['VARY','Surfaces and lighting'],['MEASURE','Success, time, energy'],['LEARN','Compare and improve']]},
  refine:{eyebrow:'LONGER TERM / PRACTICAL USE',title:'Make every iteration count.',description:'Refine object rejection, wheel design, and the collection basket. Explore a return-to-base workflow and liner handoff so people can collect and sort the waste with less repetitive pickup work.',steps:[['REFINE','Improve the design'],['RETURN','Explore base handoff'],['SUPPORT','Help maintenance teams']]}
};
const tabs=[...document.querySelectorAll('[data-goal]')];
function selectGoal(tab){const data=goals[tab.dataset.goal];tabs.forEach(t=>{const active=t===tab;t.setAttribute('aria-selected',String(active));t.tabIndex=active?0:-1});document.querySelector('#goal-panel').setAttribute('aria-labelledby',tab.id);document.querySelector('#goal-eyebrow').textContent=data.eyebrow;document.querySelector('#goal-title').innerHTML=data.title;document.querySelector('#goal-description').textContent=data.description;document.querySelectorAll('.workflow>div').forEach((node,i)=>{node.querySelector('strong').textContent=data.steps[i][0];node.querySelector('small').textContent=data.steps[i][1]})}
tabs.forEach((tab,i)=>{tab.addEventListener('click',()=>selectGoal(tab));tab.addEventListener('keydown',e=>{let next;if(e.key==='ArrowRight')next=(i+1)%tabs.length;if(e.key==='ArrowLeft')next=(i+tabs.length-1)%tabs.length;if(e.key==='Home')next=0;if(e.key==='End')next=tabs.length-1;if(next!==undefined){e.preventDefault();tabs[next].focus();selectGoal(tabs[next])}})});
const cadModel=document.querySelector('#cad-model'), heroModel=document.querySelector('#hero-model'), rotationButton=document.querySelector('#rotate-toggle');
function setRotation(rotate){cadModel.autoRotate=rotate;rotationButton.setAttribute('aria-pressed',String(rotate));rotationButton.setAttribute('aria-label',rotate?'Pause model rotation':'Start model rotation');rotationButton.firstElementChild.textContent=rotate?'Ⅱ':'↻';document.querySelector('#rotation-label').textContent=rotate?'Pause rotation':'Start rotation'}
rotationButton.addEventListener('click',()=>setRotation(!cadModel.autoRotate));
document.querySelectorAll('[data-orbit]').forEach(button=>button.addEventListener('click',()=>{cadModel.cameraOrbit=button.dataset.orbit;setRotation(false);document.querySelectorAll('[data-orbit]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)))}));
const fullscreenButton=document.querySelector('#fullscreen-toggle'),shell=document.querySelector('#viewer-shell');
let previousOverflow='',inertBackground=new Map();
function expandModel(active,{restoreFocus=true}={}){
  if(active===shell.classList.contains('is-expanded'))return;
  if(active){
    previousOverflow=document.body.style.overflow;
    for(let current=shell;current&&current!==document.body;current=current.parentElement){
      const parent=current.parentElement;if(!parent)break;
      for(const sibling of parent.children){if(sibling!==current&&!inertBackground.has(sibling)){inertBackground.set(sibling,sibling.inert);sibling.inert=true}}
    }
    shell.setAttribute('role','dialog');shell.setAttribute('aria-modal','true');shell.setAttribute('aria-labelledby','cad-model-name');
  }else{
    inertBackground.forEach((wasInert,node)=>{node.inert=wasInert});inertBackground.clear();
    shell.removeAttribute('role');shell.removeAttribute('aria-modal');shell.removeAttribute('aria-labelledby');
  }
  shell.classList.toggle('is-expanded',active);document.body.style.overflow=active?'hidden':previousOverflow||'';
  fullscreenButton.setAttribute('aria-label',active?'Exit model fullscreen':'Enter model fullscreen');fullscreenButton.setAttribute('aria-pressed',String(active));fullscreenButton.lastElementChild.textContent=active?'Exit full screen':'Full screen';
  if(active||restoreFocus)fullscreenButton.focus();
}
function keepViewerFocus(e){
  if(e.key!=='Tab'||!shell.classList.contains('is-expanded'))return;
  const items=[...shell.querySelectorAll('button,a[href],model-viewer,[tabindex]:not([tabindex="-1"])')].filter(node=>!node.hidden&&!node.disabled&&node.getClientRects().length);
  const first=items[0],last=items[items.length-1],focused=document.activeElement;
  if(!first){e.preventDefault();shell.focus();return}
  if(e.shiftKey&&(focused===first||focused===shell||!shell.contains(focused))){e.preventDefault();last.focus()}
  else if(!e.shiftKey&&(focused===last||focused===shell||!shell.contains(focused))){e.preventDefault();first.focus()}
}

fullscreenButton.addEventListener('click',()=>expandModel(!shell.classList.contains('is-expanded')));
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&shell.classList.contains('is-expanded')){e.preventDefault();expandModel(false)}else keepViewerFocus(e)});
const modelTabs=[...document.querySelectorAll('[data-cad]')];
const cadSources={
  drivetrain:{src:'assets/atcr1-chassis.glb',orbit:'140deg 65deg auto',name:'DRIVETRAIN / CHASSIS STUDY',alt:'Interactive ATCR 1 chassis and drivetrain CAD, including the base, wheel, battery and belt drive.',note:'Current chassis and drivetrain export. Arm and collection system integration are in development.',url:'https://cad.onshape.com/documents/6bc8b61fd5ccb2c86693b918/w/b849feea18db3ae0097c1a09/e/0ae495cec4dded4f92d2ce52',link:'Open drivetrain CAD in Onshape'},
  arm:{src:'assets/atcr1-so-arm.glb',orbit:'40deg 65deg auto',name:'SO ARM / ASSEMBLY CAD',alt:'Interactive SO robotic arm, including articulated joints, servo housings, base and gripper, exported from the robot assembly.',note:'Standalone arm from Assembly 4. The CAD import is named “SO_ARM_100 Assembly”; the project’s selected hardware is SO-101. Robot integration is in development.',url:'https://cad.onshape.com/documents/6bc8b61fd5ccb2c86693b918/w/b849feea18db3ae0097c1a09/e/23c9b71182c3074b8e07babd',link:'Open arm assembly in Onshape'}
};
let modelFailed=false,modelRetryCount=0;
function requestModel(data){
  const sameSource=(cadModel.getAttribute('src')||'').split('?')[0]===data.src;
  if(!sameSource||modelFailed){
    const retry=sameSource&&modelFailed;modelFailed=false;
    shell.setAttribute('aria-busy','true');document.querySelector('.viewer-loading').classList.remove('hide');document.querySelector('#viewer-error').hidden=true;
    cadModel.setAttribute('src',data.src+(retry?'?retry='+ ++modelRetryCount:''));
  }
}
function selectModel(tab){
  if(shell.classList.contains('is-expanded'))expandModel(false,{restoreFocus:false});
  const key=tab.dataset.cad,whole=key==='whole';
  modelTabs.forEach(t=>{t.setAttribute('aria-selected',String(t===tab));t.tabIndex=t===tab?0:-1});
  document.querySelector('#cad-module-panel').setAttribute('aria-labelledby',tab.id);
  shell.hidden=whole;document.querySelector('#cad-model-notes').hidden=whole;document.querySelector('#whole-robot-coming').hidden=!whole;document.querySelector('#cad-source-link').hidden=whole;
  setRotation(false);
  if(whole)return;
  const data=cadSources[key];
  requestModel(data);
  cadModel.setAttribute('alt',data.alt);cadModel.setAttribute('camera-orbit',data.orbit);
  document.querySelector('#cad-model-name').textContent=data.name;document.querySelector('#cad-snapshot-note').textContent=data.note;
  const link=document.querySelector('#cad-source-link');link.href=data.url;link.replaceChildren(document.createTextNode(data.link+' '));const arrow=document.createElement('span');arrow.textContent='↗';link.append(arrow);
  document.querySelector('#cad-download').href=data.src;document.querySelector('#viewer-error').hidden=true;
  document.querySelectorAll('[data-orbit]').forEach((button,i)=>{if(i===0)button.dataset.orbit=data.orbit;button.setAttribute('aria-pressed',String(i===0))});
}
modelTabs.forEach((tab,i)=>{tab.addEventListener('click',()=>selectModel(tab));tab.addEventListener('keydown',e=>{let next;if(e.key==='ArrowRight')next=(i+1)%modelTabs.length;if(e.key==='ArrowLeft')next=(i+modelTabs.length-1)%modelTabs.length;if(e.key==='Home')next=0;if(e.key==='End')next=modelTabs.length-1;if(next!==undefined){e.preventDefault();modelTabs[next].focus();selectModel(modelTabs[next])}})});
cadModel.addEventListener('error',()=>{modelFailed=true;shell.setAttribute('aria-busy','false');document.querySelector('#viewer-error').hidden=false;document.querySelector('.viewer-loading').classList.add('hide')});
cadModel.addEventListener('load',()=>{modelFailed=false;shell.setAttribute('aria-busy','false');document.querySelector('#viewer-error').hidden=true;document.querySelector('.viewer-loading').classList.add('hide')});
document.querySelector('#cad-retry').addEventListener('click',()=>{const active=modelTabs.find(tab=>tab.getAttribute('aria-selected')==='true')||modelTabs[0];requestModel(cadSources[active.dataset.cad]);rotationButton.focus()});
heroModel.addEventListener('error',()=>{const poster=document.querySelector('.model-loading');if(poster)poster.textContent='3D preview unavailable. Explore the CAD section below.'});
if(matchMedia('(prefers-reduced-motion: reduce)').matches){heroModel.removeAttribute('auto-rotate');cadModel.removeAttribute('auto-rotate');setRotation(false)}
