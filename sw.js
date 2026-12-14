/* 포켓북 서비스 워커: 오프라인에서도 마지막으로 본 화면을 열 수 있게 함.
   같은 주소(github.io)의 파일만 다루고, 구글 시트·지도 등 외부 요청은 건드리지 않음. */
const V='pocketbook-2026-12-14b';
const SHELL=['./','./index.html','./manifest.webmanifest','./logo.png','./icons/icon-192.png?v=2',
 './img/ajou-wordmark.png','./img/chito-megaphone.png','./img/chito-stop.png','./img/chito-study.png','./img/chito-thumb.png'];
self.addEventListener('install',e=>{e.waitUntil(caches.open(V).then(c=>Promise.allSettled(SHELL.map(u=>c.add(u)))).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==V).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{
  const r=e.request;if(r.method!=='GET')return;
  const u=new URL(r.url);if(u.origin!==location.origin)return;
  const net=()=>fetch(r).then(res=>{if(res.ok){const cp=res.clone();caches.open(V).then(c=>c.put(r,cp))}return res});
  // 페이지·데이터(json)는 항상 새 버전 먼저, 실패하면 저장본
  if(r.mode==='navigate'||/\.(html|json|webmanifest)$/.test(u.pathname)||u.pathname.endsWith('/')){
    e.respondWith(net().catch(()=>caches.match(r).then(m=>m||caches.match('./index.html'))));return}
  // 그림 등은 저장본 먼저 보여 주고 뒤에서 갱신
  e.respondWith(caches.match(r).then(m=>{const n=net().catch(()=>m);return m||n}));
});
