importScripts('https://www.gstatic.com/firebasejs/10.12.0/firebase-app-compat.js');
importScripts('https://www.gstatic.com/firebasejs/10.12.0/firebase-messaging-compat.js');

let firebaseInitialized = false;

async function initFirebase() {
    if (firebaseInitialized) return true;
    try {
        const response = await fetch('/api/auth/firebase-config');
        const config = await response.json();
        if (config && config.apiKey) {
            firebase.initializeApp(config);
            firebaseInitialized = true;
            return true;
        }
    } catch (e) {
        console.log('[FCM SW] Failed to fetch firebase config:', e);
    }
    return false;
}

self.addEventListener('install', event => {
    event.waitUntil(initFirebase());
    self.skipWaiting();
});

self.addEventListener('activate', event => {
    event.waitUntil(Promise.all([
        initFirebase(),
        self.clients.claim()
    ]));
});

self.addEventListener('message', event => {
    if (event.data && event.data.type === 'FIREBASE_CONFIG') {
        if (!firebaseInitialized) {
            try {
                firebase.initializeApp(event.data.config);
                firebaseInitialized = true;
            } catch (e) {}
        }
    }
});

self.addEventListener('push', event => {
    let data = {};
    let title = 'ChittoorEats';
    let body = '';

    try {
        if (event.data) {
            const payload = event.data.json();
            title = payload.notification?.title || payload.data?.title || 'ChittoorEats';
            body = payload.notification?.body || payload.data?.body || '';
            data = payload.data || {};
        }
    } catch (e) {
        try {
            body = event.data ? event.data.text() : '';
        } catch (e2) {}
    }

    const options = {
        body: body,
        icon: '/static/images/icon-192x192.png',
        badge: '/static/images/icon-96x96.png',
        data: data,
        vibrate: [200, 100, 200],
        tag: data.order_id || data.type || 'chittooreats',
        renotify: true,
        requireInteraction: true,
    };

    event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', event => {
    event.notification.close();
    const data = event.notification.data;
    let url = '/';
    if (data && data.order_id) {
        url = '/track/' + data.order_id;
    }
    event.waitUntil(
        clients.matchAll({ type: 'window', includeUncontrolled: true }).then(clientList => {
            for (const client of clientList) {
                if ('focus' in client) return client.focus();
            }
            return clients.openWindow(url);
        })
    );
});

initFirebase().then(ok => {
    if (ok) {
        const messaging = firebase.messaging();
        messaging.onBackgroundMessage(payload => {
            const title = payload.notification?.title || 'ChittoorEats';
            const options = {
                body: payload.notification?.body || '',
                icon: '/static/images/icon-192x192.png',
                badge: '/static/images/icon-96x96.png',
                data: payload.data || {},
                vibrate: [200, 100, 200],
                tag: payload.data?.order_id || payload.data?.type || 'chittooreats',
                renotify: true,
                requireInteraction: true,
            };
            self.registration.showNotification(title, options);
        });
    }
});
