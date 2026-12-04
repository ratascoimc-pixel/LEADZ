// No offline cache: private dashboards, credentials, and API responses stay on the network.
self.addEventListener('install',event=>{event.waitUntil(self.skipWaiting())});
self.addEventListener('activate',event=>{event.waitUntil(self.clients.claim())});
self.addEventListener('fetch',event=>{if(event.request.method==='GET' && event.request.mode==='navigate')event.respondWith(fetch(event.request).catch(()=>new Response('LEADZ requires an internet connection. Reconnect and reopen the app.',{status:503,headers:{'Content-Type':'text/plain','Cache-Control':'no-store'}})))});
