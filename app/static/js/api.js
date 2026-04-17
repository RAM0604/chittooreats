const API = {
    BASE: '/api',

    getToken() { return localStorage.getItem('ce_token'); },
    getRefresh() { return localStorage.getItem('ce_refresh'); },
    getUser() { try { return JSON.parse(localStorage.getItem('ce_user')); } catch { return null; } },
    getRole() { return localStorage.getItem('ce_role'); },

    setAuth(data) {
        localStorage.setItem('ce_token', data.access_token);
        localStorage.setItem('ce_refresh', data.refresh_token);
        localStorage.setItem('ce_role', data.role);
        localStorage.setItem('ce_user', JSON.stringify({ id: data.user_id, name: data.name, role: data.role }));
    },

    clearAuth() {
        localStorage.removeItem('ce_token');
        localStorage.removeItem('ce_refresh');
        localStorage.removeItem('ce_role');
        localStorage.removeItem('ce_user');
    },

    isLoggedIn() { return !!this.getToken(); },

    async request(method, path, body = null) {
        const headers = { 'Content-Type': 'application/json' };
        const token = this.getToken();
        if (token) headers['Authorization'] = `Bearer ${token}`;

        const opts = { method, headers };
        if (body) opts.body = JSON.stringify(body);

        const res = await fetch(this.BASE + path, opts);

        if (res.status === 401) {
            const refreshed = await this.refreshToken();
            if (refreshed) {
                headers['Authorization'] = `Bearer ${this.getToken()}`;
                const retry = await fetch(this.BASE + path, { ...opts, headers });
                if (!retry.ok) throw await retry.json();
                return retry.json();
            } else {
                this.clearAuth();
                return null;
            }
        }

        if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Something went wrong' }));
            throw err;
        }
        return res.json();
    },

    async upload(path, formData) {
        const headers = {};
        const token = this.getToken();
        if (token) headers['Authorization'] = `Bearer ${token}`;
        const res = await fetch(this.BASE + path, { method: 'POST', headers, body: formData });
        if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Upload failed' }));
            throw err;
        }
        return res.json();
    },

    async refreshToken() {
        const refresh = this.getRefresh();
        if (!refresh) return false;
        try {
            const res = await fetch(this.BASE + '/auth/refresh', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ refresh_token: refresh })
            });
            if (!res.ok) return false;
            const data = await res.json();
            this.setAuth(data);
            return true;
        } catch { return false; }
    },

    get(path) { return this.request('GET', path); },
    post(path, body) { return this.request('POST', path, body); },
    put(path, body) { return this.request('PUT', path, body); },
    patch(path, body) { return this.request('PATCH', path, body); },
    delete(path) { return this.request('DELETE', path); }
};

const Cart = {
    KEY: 'ce_cart',
    RESTAURANT_KEY: 'ce_cart_restaurant',

    getItems() { try { return JSON.parse(localStorage.getItem(this.KEY)) || []; } catch { return []; } },
    getRestaurant() { try { return JSON.parse(localStorage.getItem(this.RESTAURANT_KEY)); } catch { return null; } },

    setItems(items) { localStorage.setItem(this.KEY, JSON.stringify(items)); },
    setRestaurant(r) { localStorage.setItem(this.RESTAURANT_KEY, JSON.stringify(r)); },

    addItem(item, restaurant) {
        const current = this.getRestaurant();
        if (current && current.id !== restaurant.id) {
            if (!confirm('Your cart has items from another restaurant. Clear cart and add this item?')) return false;
            this.clear();
        }
        this.setRestaurant(restaurant);
        const items = this.getItems();
        const existing = items.find(i => i.id === item.id);
        if (existing) { existing.quantity++; }
        else { items.push({ ...item, quantity: 1 }); }
        this.setItems(items);
        return true;
    },

    updateQuantity(itemId, qty) {
        let items = this.getItems();
        if (qty <= 0) { items = items.filter(i => i.id !== itemId); }
        else {
            const item = items.find(i => i.id === itemId);
            if (item) item.quantity = qty;
        }
        this.setItems(items);
        if (items.length === 0) this.clear();
    },

    getTotal() { return this.getItems().reduce((sum, i) => sum + i.price * i.quantity, 0); },
    getCount() { return this.getItems().reduce((sum, i) => sum + i.quantity, 0); },
    clear() { localStorage.removeItem(this.KEY); localStorage.removeItem(this.RESTAURANT_KEY); }
};

const NotificationManager = {
    pollInterval: null,

    async init() {
        if (!API.isLoggedIn()) return;
        this.updateBadge();
        this.pollInterval = setInterval(() => this.updateBadge(), 30000);
    },

    async updateBadge() {
        try {
            const data = await API.get('/notifications/unread-count');
            const badge = document.getElementById('notif-badge');
            if (badge) {
                badge.textContent = data.count;
                badge.style.display = data.count > 0 ? 'flex' : 'none';
            }
        } catch(e) {}
    },

    async loadNotifications() {
        try {
            const data = await API.get('/notifications');
            return data;
        } catch(e) { return { notifications: [], unread_count: 0 }; }
    },

    async markAllRead() {
        try {
            await API.post('/notifications/mark-read');
            this.updateBadge();
        } catch(e) {}
    },

    destroy() {
        if (this.pollInterval) clearInterval(this.pollInterval);
    }
};

const RealtimeManager = {
    client: null,
    channels: {},

    async init() {
        if (this.client) return this.client;
        try {
            const config = await API.get('/realtime/pusher/config');
            if (!config.enabled || !window.Pusher) return null;
            this.client = new Pusher(config.key, { cluster: config.cluster });
            return this.client;
        } catch(e) { return null; }
    },

    async subscribe(channelName, events = {}) {
        const client = await this.init();
        if (!client) return null;
        if (!this.channels[channelName]) {
            this.channels[channelName] = client.subscribe(channelName);
        }
        Object.entries(events).forEach(([eventName, handler]) => {
            this.channels[channelName].bind(eventName, handler);
        });
        return this.channels[channelName];
    },

    unsubscribe(channelName) {
        if (this.client && this.channels[channelName]) {
            this.client.unsubscribe(channelName);
            delete this.channels[channelName];
        }
    }
};

function showToast(message, duration = 3000) {
    const container = document.getElementById('toast-container');
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = 'toast';
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => { toast.remove(); }, duration);
}

function formatPrice(amount) {
    return '₹' + Number(amount).toFixed(0);
}

function timeAgo(dateStr) {
    if (!dateStr) return '';
    const d = new Date(dateStr);
    const now = new Date();
    const diff = Math.floor((now - d) / 1000);
    if (diff < 60) return 'just now';
    if (diff < 3600) return Math.floor(diff / 60) + 'm ago';
    if (diff < 86400) return Math.floor(diff / 3600) + 'h ago';
    return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
}

function formatDate(dateStr) {
    if (!dateStr) return '';
    return new Date(dateStr).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function playNotificationSound() {
    try {
        const ctx = new (window.AudioContext || window.webkitAudioContext)();
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.frequency.value = 800;
        gain.gain.value = 0.3;
        osc.start();
        gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.5);
        osc.stop(ctx.currentTime + 0.5);
    } catch(e) {}
}

function playOrderAlert() {
    try {
        const ctx = new (window.AudioContext || window.webkitAudioContext)();
        [0, 0.15, 0.3].forEach(delay => {
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.frequency.value = 900;
            gain.gain.value = 0.4;
            osc.start(ctx.currentTime + delay);
            gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + delay + 0.12);
            osc.stop(ctx.currentTime + delay + 0.12);
        });
    } catch(e) {}
}
