/* Test double for resource:///org/gnome/shell/extensions/extension.js (gettext only).
   The Shell installs String.prototype.format (js/ui/environment.js); mimic %s/%d/%%. */
if (!String.prototype.format) {
    String.prototype.format = function (...args) {
        let i = 0;
        return this.replace(/%([sd%])/g, (m, c) => {
            if (c === '%')
                return '%';
            let arg = args[i++];
            return c === 'd' ? String(parseInt(arg)) : String(arg);
        });
    };
}
export const gettext = s => s;
