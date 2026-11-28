/* Test double for resource:///org/gnome/shell/ui/main.js (messageTray only). */
export const messageTray = {
    sources: [],
    add(source) {
        if (source.disposed)
            throw new Error('disposed source added to the tray');
        if (this.sources.includes(source))
            return;
        this.sources.push(source);
        source.connect('destroy', () => {
            this.sources.splice(this.sources.indexOf(source), 1);
        });
    },
};
