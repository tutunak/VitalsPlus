/* Test double for resource:///org/gnome/shell/ui/messageTray.js, both API generations.
   Mirrors the upstream behaviour the notifier depends on (read at 45.8, 46.0, 50.6, main):
   - Source.destroy() destroys its notifications, emits 'destroy', then is disposed;
   - destroying a source's last notification destroys the source (unless it is already being destroyed);
   - 46+: removing a notification twice throws; adding to a disposed source is an error here. */
import {events} from './state.js';

export const Urgency = {LOW: 0, NORMAL: 1, HIGH: 2, CRITICAL: 3};
export const NotificationDestroyedReason = {EXPIRED: 1, DISMISSED: 2, SOURCE_CLOSED: 3, REPLACED: 4};

class Emitter {
    constructor() {
        this._handlers = [];
    }

    connect(signal, callback) {
        this._handlers.push({signal, callback});
        return this._handlers.length;
    }

    emit(signal, ...args) {
        for (let {signal: s, callback} of this._handlers.slice()) {
            if (s === signal)
                callback(this, ...args);
        }
    }
}

class NotificationBase extends Emitter {
    destroy(reason = NotificationDestroyedReason.DISMISSED) {
        events.push(['destroy-notification', this.title, reason]);
        this.emit('destroy', reason);
    }
}

class SourceBase extends Emitter {
    constructor() {
        super();
        this.notifications = [];
        this.disposed = false;
    }

    _push(notification) {
        if (this.disposed)
            throw new Error('notification added to a disposed source');
        if (this.notifications.includes(notification))
            return;
        notification.connect('destroy', () => this._onNotificationDestroy(notification));
        this.notifications.push(notification);
        events.push(['add-notification', notification.title]);
    }

    _onNotificationDestroy(notification) {
        let index = this.notifications.indexOf(notification);
        if (index < 0)
            throw new Error('Notification was already removed previously');
        this.notifications.splice(index, 1);
        if (!this._inDestruction && this.notifications.length === 0)
            this.destroy();
    }

    destroy(reason) {
        if (this.disposed)
            throw new Error('source destroyed twice');
        this._inDestruction = true;
        while (this.notifications.length > 0)
            this.notifications[0].destroy(reason);
        events.push(['destroy-source', this.title, reason]);
        this.emit('destroy', reason);
        this.disposed = true;
    }
}

// --- 46+ : GObject-property constructors -------------------------------------------
class Source46 extends SourceBase {
    constructor(params) {
        super();
        if (typeof params !== 'object' || params === null)
            throw new Error('46+ Source takes a params object');
        this.title = params.title;
        this.icon = params.icon;
    }

    addNotification(notification) {
        this._push(notification);
    }
}

class Notification46 extends NotificationBase {
    constructor(params) {
        super();
        if (typeof params !== 'object' || params === null || !params.source)
            throw new Error('46+ Notification takes a params object with source');
        let {source, title, body, gicon, urgency = Urgency.NORMAL} = params;
        if (!Object.values(Urgency).includes(urgency))
            throw new Error('out of range');
        Object.assign(this, {source, title, body, gicon, urgency});
    }
}

// --- 45 : positional constructors ---------------------------------------------------
class Source45 extends SourceBase {
    constructor(title, iconName) {
        super();
        if (typeof title !== 'string')
            throw new Error('45 Source takes (title, iconName)');
        this.title = title;
        this.iconName = iconName;
    }

    getIcon() {
        return {themed: this.iconName};
    }

    showNotification(notification) {
        this._push(notification);
    }
}

class Notification45 extends NotificationBase {
    constructor(source, title, banner, params = {}) {
        super();
        if (!(source instanceof Source45))
            throw new Error('45 Notification takes (source, title, banner, params)');
        Object.assign(this, {source, title, body: banner, gicon: params.gicon ?? null, urgency: Urgency.NORMAL});
    }

    setUrgency(urgency) {
        this.urgency = urgency;
    }
}

const modern = parseInt(globalThis.VITALS_TEST_SHELL_VERSION) >= 46;
export const Source = modern ? Source46 : Source45;
export const Notification = modern ? Notification46 : Notification45;
