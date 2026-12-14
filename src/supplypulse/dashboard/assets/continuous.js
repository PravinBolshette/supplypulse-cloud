// One same-origin connection for the signed-in workspace. Only a refresh hint
// travels over SSE. Dash still fetches all business data with the current role.
(() => {
    if (!window.EventSource) return;
    let source, workspace, timer, online = false, revision = 0;
    function signal() {
        if (timer) return;
        timer = setTimeout(() => {
            timer = null;
            if (workspace && workspace.isConnected && window.dash_clientside?.set_props) {
                window.dash_clientside.set_props("live-push", {data:{online, revision:++revision}});
            }
        }, 100);
    }
    function close() {
        source?.close();
        source = workspace = null;
        online = false;
        clearTimeout(timer);
        timer = null;
    }
    function connect() {
        const page = document.getElementById("live-page");
        if (!page) {
            if (source) close();
            return;
        }
        if (page === workspace) return;
        workspace = page;
        if (source) return signal();
        source = new EventSource("/live/events");
        source.onmessage = () => { online = true; signal(); };
        source.onerror = () => { online = false; signal(); };
    }
    new MutationObserver(connect).observe(document.documentElement, {childList:true, subtree:true});
    window.addEventListener("pagehide", close);
    window.addEventListener("pageshow", connect);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) { connect(); signal(); }
    });
})();
