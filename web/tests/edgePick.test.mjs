import test from "node:test";
import assert from "node:assert/strict";
import * as THREE from "three";
import { loadModule } from "./load-module.mjs";

test("every side of a rectangular perimeter picks the same whole loop without a diagonal", async () => {
  const window=new EventTarget();
  const {edgeOverlay}=await loadModule("../src/viewport/edges.ts",{three:THREE},{window});
  const canvas=new EventTarget();canvas.style={};canvas.getBoundingClientRect=()=>({left:0,top:0,width:200,height:200});
  const camera=new THREE.PerspectiveCamera(90,1,.1,100);camera.position.set(0,0,10);camera.lookAt(0,0,0);camera.updateMatrixWorld();
  const vp={renderer:{domElement:canvas},camera,overlayRoot:new THREE.Group(),modelRoot:new THREE.Group(),raycaster:new THREE.Raycaster()};
  const rim={id:"rim_outer",label:"Outer opening rim (4 sides)",points:[[-3,-2,0],[3,-2,0],[3,2,0],[-3,2,0],[-3,-2,0]]};
  const chosen=[];
  const cleanup=edgeOverlay(vp,[rim],rim.id,new THREE.Matrix4(),id=>chosen.push(id));
  function pointer(type,x,y){const e=new Event(type);Object.assign(e,{clientX:x,clientY:y,button:0});canvas.dispatchEvent(e);}
  for(const [x,y] of [[100,120],[130,100],[100,80],[70,100]]){
    pointer("pointermove",x,y);assert.equal(canvas.title,rim.label);
    pointer("pointerdown",x,y);pointer("pointerup",x,y);assert.equal(chosen.at(-1),rim.id);
  }
  pointer("pointermove",100,100);assert.equal(canvas.style.cursor,"");
  const line=vp.overlayRoot.children[0].children[0];
  assert.equal(line.geometry.attributes.position.count,5);assert.equal(line.material.color.getHex(),0xffc857);
  cleanup();assert.equal(vp.overlayRoot.children.length,0);
});

test("edge overlay picks a closed ring in CSS pixels, transforms source coordinates and rejects hidden edges", async () => {
  const window = new EventTarget();
  const {edgeOverlay,closestSegment}=await loadModule("../src/viewport/edges.ts",{three:THREE},{window});
  assert.equal(closestSegment(5,4,new THREE.Vector2(0,0),new THREE.Vector2(10,0)).distance,4);
  const canvas=new EventTarget();canvas.style={};canvas.getBoundingClientRect=()=>({left:0,top:0,width:200,height:200});
  const camera=new THREE.PerspectiveCamera(90,1,0.1,100);camera.position.set(0,0,10);camera.lookAt(0,0,0);camera.updateMatrixWorld();
  const vp={renderer:{domElement:canvas},camera,overlayRoot:new THREE.Group(),modelRoot:new THREE.Group(),raycaster:new THREE.Raycaster()};
  const circle={id:"rim",label:"Top circular rim",points:Array.from({length:65},(_,i)=>[2*Math.cos(i*Math.PI/32),2*Math.sin(i*Math.PI/32),0])};
  const chosen=[];
  function pointer(type,x,y){const e=new Event(type);Object.assign(e,{clientX:x,clientY:y,button:0});canvas.dispatchEvent(e);}
  let cleanup=edgeOverlay(vp,[circle],null,new THREE.Matrix4(),id=>chosen.push(id));
  pointer("pointermove",124,100);assert.equal(canvas.style.cursor,"pointer");assert.equal(canvas.title,circle.label);
  pointer("pointerdown",124,100);pointer("pointerup",124,100);assert.equal(chosen.at(-1),"rim");
  pointer("pointermove",140,100);assert.equal(canvas.style.cursor,"");
  const esc=new Event("keydown");Object.assign(esc,{key:"Escape"});window.dispatchEvent(esc);assert.equal(chosen.at(-1),null);
  const wall=new THREE.Mesh(new THREE.PlaneGeometry(10,10),new THREE.MeshBasicMaterial());wall.position.z=1;vp.modelRoot.add(wall);vp.modelRoot.updateMatrixWorld(true);
  pointer("pointermove",120,100);assert.equal(canvas.style.cursor,"");
  cleanup();assert.equal(vp.overlayRoot.children.length,0);vp.modelRoot.remove(wall);wall.geometry.dispose();wall.material.dispose();
  // Shift the source 2 mm: its rightmost rim moves 20 CSS pixels. Other assembly roots never participate.
  const frame=new THREE.Matrix4().makeTranslation(2,0,0);vp.overlayRoot.matrixAutoUpdate=false;vp.overlayRoot.matrix.copy(frame);
  cleanup=edgeOverlay(vp,[circle],null,frame,id=>chosen.push(id));
  pointer("pointermove",140,100);assert.equal(canvas.style.cursor,"pointer");
  pointer("pointerdown",140,100);pointer("pointerup",155,100);assert.equal(chosen.at(-1),null,"orbit cannot select");
  cleanup();assert.equal(canvas.title,"");
});
