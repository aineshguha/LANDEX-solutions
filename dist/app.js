const menu = document.querySelector('.menu-toggle');
const nav = document.querySelector('#navigation');
function closeMenu({restoreFocus=false}={}){menu.setAttribute('aria-expanded','false');nav.classList.remove('is-open');menu.setAttribute('aria-label','Open navigation');if(restoreFocus)menu.focus()}
menu.addEventListener('click',()=>{const open=menu.getAttribute('aria-expanded')!=='true';menu.setAttribute('aria-expanded',String(open));menu.setAttribute('aria-label',open?'Close navigation':'Open navigation');nav.classList.toggle('is-open',open)});
nav.querySelectorAll('a').forEach(a=>a.addEventListener('click',closeMenu));
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&menu.getAttribute('aria-expanded')==='true')closeMenu({restoreFocus:true})});
const goals={
  build:{eyebrow:'Next step · System integration',title:'One robot.<br>One connected workflow.',description:'Connect camera-based detection, autonomous approach, SO-101 grasping, and deposit into an onboard basket. Develop selective collection that leaves uncertain or potentially hazardous objects alone.',steps:[['DETECT','See ordinary litter'],['APPROACH','Navigate to the object'],['COLLECT','Grasp and deposit']]},
  test:{eyebrow:'Next step · Controlled testing',title:'Learn from the ground up.',description:'Evaluate the robot on pavement, grass, and sand, in varied lighting. Measure collection success, time per pickup, navigation reliability, and energy use before making performance claims.',steps:[['VARY','Surfaces and lighting'],['MEASURE','Success, time, energy'],['LEARN','Compare and improve']]},
  refine:{eyebrow:'Longer term · Practical use',title:'Make every iteration count.',description:'Refine object rejection, wheel design, and the collection basket. Explore a return-to-base workflow and liner handoff so people can collect and sort the waste with less repetitive pickup work.',steps:[['REFINE','Improve the design'],['RETURN','Explore base handoff'],['SUPPORT','Help maintenance teams']]}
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
  const items=[...shell.querySelectorAll('button,a[href],model-viewer,input[type=range],select,[tabindex]:not([tabindex="-1"])')].filter(node=>!node.hidden&&!node.disabled&&node.getClientRects().length);
  const first=items[0],last=items[items.length-1],focused=document.activeElement;
  if(!first){e.preventDefault();shell.focus();return}
  if(e.shiftKey&&(focused===first||focused===shell||!shell.contains(focused))){e.preventDefault();last.focus()}
  else if(!e.shiftKey&&(focused===last||focused===shell||!shell.contains(focused))){e.preventDefault();first.focus()}
}

fullscreenButton.addEventListener('click',()=>expandModel(!shell.classList.contains('is-expanded')));
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&shell.classList.contains('is-expanded')){e.preventDefault();expandModel(false)}else keepViewerFocus(e)});
const modelTabs=[...document.querySelectorAll('[data-cad]')];
const assemblyUrl = 'https://cad.onshape.com/documents/6bc8b61fd5ccb2c86693b918/w/b849feea18db3ae0097c1a09/e/a9fada5335aa5cd8261f3426';
const cadSources = {
  drivetrain: {
    src: 'assets/atcr1-drivetrain-motion.glb?v=assembly5',
    orbit: '140deg 65deg auto',
    name: 'Drivetrain · Assembly 5',
    alt: 'ATCR 1 drivetrain from Onshape Assembly 5. Use the motion controls to turn the wheels.',
    note: 'Chassis and drivetrain geometry from Assembly 5. Use the wheel control to turn the drive system.'
  },
  whole: {
    src: 'assets/atcr1-full-motion.glb?v=assembly5',
    orbit: '140deg 65deg auto',
    name: 'Full robot · Assembly 5',
    alt: 'Full ATCR 1 robot assembly, including the drivetrain, collection basket, and arm. Use the motion controls to turn the wheels and pose the arm.',
    note: 'The full Assembly 5 export shows how the drivetrain, collection basket, and SO arm fit together.'
  },
  arm: {
    src: 'assets/atcr1-arm-motion.glb?v=assembly5',
    orbit: '40deg 65deg auto',
    name: 'SO arm · Assembly 5',
    alt: 'SO arm from Onshape Assembly 5. Use the joint controls to turn the base, pose the links, and move the gripper.',
    note: 'Standalone view of the arm subassembly. Assembly 5 names this CAD reference SO_ARM_100 Assembly. The selected project hardware is SO-101.'
  }
};
let selectedModelKey = 'whole';
let motionControls;
const motionPanel = document.querySelector('#cad-motion');
const motionViewport = document.querySelector('#cad-viewport');
if (motionPanel && motionViewport && typeof window.LandexMotion?.mount === 'function') {
  fetch('assets/cad-motion.json?v=assembly5')
    .then(response => {
      if (!response.ok) throw new Error('Motion controls are unavailable.');
      return response.json();
    })
    .then(models => {
      motionControls = window.LandexMotion.mount({
        viewer: cadModel,
        panel: motionPanel,
        viewport: motionViewport,
        models,
        initialMode: selectedModelKey,
        onDragMode: () => setRotation(false)
      });
    })
    .catch(() => {
      motionPanel.hidden = false;
      motionPanel.textContent = 'Part controls are unavailable. Open Assembly 5 in Onshape to move the joints.';
    });
}
let modelFailed=false,modelRetryCount=0;
function requestModel(data){
  const sameSource = (cadModel.getAttribute('src') || '').split('?')[0] === data.src.split('?')[0];
  if(!sameSource||modelFailed){
    const retry=sameSource&&modelFailed;modelFailed=false;
    shell.setAttribute('aria-busy','true');document.querySelector('.viewer-loading').classList.remove('hide');document.querySelector('#viewer-error').hidden=true;
    motionControls?.beginLoad();
    cadModel.setAttribute('src', data.src + (retry ? '&retry=' + ++modelRetryCount : ''));
  }
}
function selectModel(tab) {
  if (shell.classList.contains('is-expanded')) expandModel(false, {restoreFocus: false});
  selectedModelKey = tab.dataset.cad;
  const data = cadSources[selectedModelKey];
  for (const modelTab of modelTabs) {
    modelTab.setAttribute('aria-selected', String(modelTab === tab));
    modelTab.tabIndex = modelTab === tab ? 0 : -1;
  }
  document.querySelector('#cad-module-panel').setAttribute('aria-labelledby', tab.id);
  setRotation(false);
  motionControls?.setMode(selectedModelKey);
  requestModel(data);
  cadModel.setAttribute('alt', data.alt);
  cadModel.setAttribute('camera-orbit', data.orbit);
  document.querySelector('#cad-model-name').textContent = data.name;
  document.querySelector('#cad-snapshot-note').textContent = data.note;
  document.querySelector('#cad-source-link').href = assemblyUrl;
  document.querySelector('#cad-download').href = data.src;
  document.querySelectorAll('[data-orbit]').forEach((button, i) => {
    if (i === 0) button.dataset.orbit = data.orbit;
    button.setAttribute('aria-pressed', String(i === 0));
  });
}
modelTabs.forEach((tab,i)=>{tab.addEventListener('click',()=>selectModel(tab));tab.addEventListener('keydown',e=>{let next;if(e.key==='ArrowRight')next=(i+1)%modelTabs.length;if(e.key==='ArrowLeft')next=(i+modelTabs.length-1)%modelTabs.length;if(e.key==='Home')next=0;if(e.key==='End')next=modelTabs.length-1;if(next!==undefined){e.preventDefault();modelTabs[next].focus();selectModel(modelTabs[next])}})});
cadModel.addEventListener('error',()=>{modelFailed=true;shell.setAttribute('aria-busy','false');document.querySelector('#viewer-error').hidden=false;document.querySelector('.viewer-loading').classList.add('hide')});
cadModel.addEventListener('load',()=>{modelFailed=false;shell.setAttribute('aria-busy','false');document.querySelector('#viewer-error').hidden=true;document.querySelector('.viewer-loading').classList.add('hide')});
document.querySelector('#cad-retry').addEventListener('click',()=>{const active=modelTabs.find(tab=>tab.getAttribute('aria-selected')==='true')||modelTabs[0];requestModel(cadSources[active.dataset.cad]);rotationButton.focus()});
heroModel.addEventListener('error',()=>{const poster=document.querySelector('.model-loading');if(poster)poster.textContent='3D preview unavailable. Explore the CAD section below.'});
if(matchMedia('(prefers-reduced-motion: reduce)').matches){heroModel.removeAttribute('auto-rotate');cadModel.removeAttribute('auto-rotate');setRotation(false)}
