document.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;

    const link = target.closest('a[data-history-back]');
    if (
        !link
        || event.defaultPrevented
        || event.button !== 0
        || event.metaKey
        || event.ctrlKey
        || event.shiftKey
        || event.altKey
    ) {
        return;
    }

    if (
        document.referrer
        && new URL(document.referrer).origin === window.location.origin
    ) {
        event.preventDefault();
        window.history.back();
    }
});
