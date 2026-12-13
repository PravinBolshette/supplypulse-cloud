document.addEventListener("input", function (event) {
    if (event.target.closest("#live-page")) event.target.dataset.edited = "yes";
}, true);
