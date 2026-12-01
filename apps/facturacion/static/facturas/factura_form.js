(function () {
    const form = document.getElementById('factura-form');
    const rowsContainer = document.getElementById('item-forms');
    const totalForms = form && form.querySelector('#id_items-TOTAL_FORMS');
    if (!form || !rowsContainer || !totalForms) return;

    const emptyTemplate = document.getElementById('empty-item-template');
    const addButton = document.getElementById('add-item');
    const receiptToggle = form.querySelector('#id_tiene_recibo');
    const receiptChoiceButtons = form.querySelectorAll('[data-tiene-recibo]');
    const receiptOptions = document.getElementById('receipt-options');
    const receiptField = form.querySelector('#id_recibo_pago');
    const receiptSourceNotice = document.getElementById('receipt-source-notice');

    function scaledValue(rawValue, decimalPlaces) {
        const value = (rawValue || '').trim();
        if (!/^\d*(\.\d*)?$/.test(value)) return null;
        const parts = value.split('.');
        if ((parts[1] || '').length > decimalPlaces) return null;
        const whole = BigInt(parts[0] || '0');
        const fraction = BigInt((parts[1] || '').padEnd(decimalPlaces, '0') || '0');
        return whole * (10n ** BigInt(decimalPlaces)) + fraction;
    }

    function formatCents(cents) {
        const value = cents < 0n ? -cents : cents;
        const digits = value.toString().padStart(3, '0');
        const integer = digits.slice(0, -2).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
        const fraction = digits.slice(-2);
        return `${cents < 0n ? '-' : ''}${integer},${fraction}`;
    }

    function updateTotals() {
        let subtotalCents = 0n;
        rowsContainer.querySelectorAll('[data-item-row]').forEach((row) => {
            const deleted = row.querySelector('input[name$="-DELETE"]');
            if (deleted && deleted.checked) return;

            const quantity = scaledValue(
                row.querySelector('input[name$="-cantidad"]')?.value,
                2
            );
            const priceCents = scaledValue(
                row.querySelector('input[name$="-precio_unitario"]')?.value,
                2
            );
            if (quantity === null || priceCents === null) {
                row.querySelector('[data-line-total]').textContent = '0,00';
                return;
            }

            const lineCents = (quantity * priceCents + 50n) / 100n;
            subtotalCents += lineCents;
            row.querySelector('[data-line-total]').textContent = formatCents(lineCents);
        });

        const ivaCents = (subtotalCents * 16n + 50n) / 100n;
        document.getElementById('subtotal-preview').textContent = formatCents(subtotalCents);
        document.getElementById('iva-preview').textContent = formatCents(ivaCents);
        document.getElementById('total-preview').textContent = formatCents(subtotalCents + ivaCents);
    }

    if (receiptToggle && receiptChoiceButtons.length) {
        function updateReceiptOptions() {
            const hasReceipt = receiptToggle.value === 'si';
            if (receiptOptions) {
                receiptOptions.style.display = hasReceipt ? '' : 'none';
            }
            if (receiptSourceNotice) {
                receiptSourceNotice.style.display = hasReceipt ? '' : 'none';
            }
            if (!hasReceipt && receiptField) receiptField.value = '';
            receiptChoiceButtons.forEach((button) => {
                button.setAttribute(
                    'aria-pressed',
                    String(button.dataset.tieneRecibo === receiptToggle.value),
                );
            });
        }

        receiptChoiceButtons.forEach((button) => {
            button.addEventListener('click', () => {
                receiptToggle.value = button.dataset.tieneRecibo;
                updateReceiptOptions();
            });
        });
        updateReceiptOptions();
    }

    function bindRemoveButtons(container) {
        container.querySelectorAll('[data-remove-item]').forEach((button) => {
            button.addEventListener('click', () => {
                const row = button.closest('[data-item-row]');
                const deleteInput = row.querySelector('input[name$="-DELETE"]');
                if (!deleteInput) return;

                const rowIndex = Number(
                    row.querySelector('[name^="items-"]').name.match(/^items-(\d+)-/)[1]
                );
                const initialForms = Number(
                    form.querySelector('#id_items-INITIAL_FORMS').value
                );
                if (rowIndex >= initialForms) {
                    row.remove();
                    reindexExtraForms(initialForms);
                    updateTotals();
                    return;
                }

                deleteInput.checked = true;
                row.style.display = 'none';
                updateTotals();
            });
        });
    }

    function reindexExtraForms(initialForms) {
        let nextIndex = initialForms;
        rowsContainer.querySelectorAll('[data-item-row]').forEach((row) => {
            const name = row.querySelector('[name^="items-"]')?.name;
            const match = name && name.match(/^items-(\d+)-/);
            if (!match || Number(match[1]) < initialForms) return;

            const oldIndex = Number(match[1]);
            if (oldIndex !== nextIndex) {
                const oldPrefix = new RegExp(`items-${oldIndex}-`, 'g');
                row.querySelectorAll('[name], [id], [for]').forEach((element) => {
                    ['name', 'id', 'for'].forEach((attribute) => {
                        const value = element.getAttribute(attribute);
                        if (value) {
                            element.setAttribute(
                                attribute,
                                value.replace(oldPrefix, `items-${nextIndex}-`),
                            );
                        }
                    });
                });
            }
            nextIndex += 1;
        });
        totalForms.value = String(nextIndex);
    }

    rowsContainer.addEventListener('input', updateTotals);
    rowsContainer.addEventListener('change', updateTotals);
    bindRemoveButtons(rowsContainer);

    if (addButton && emptyTemplate) {
        addButton.addEventListener('click', () => {
            const index = Number(totalForms.value);
            const html = emptyTemplate.innerHTML.replace(/__prefix__/g, String(index));
            rowsContainer.insertAdjacentHTML('beforeend', html);
            totalForms.value = String(index + 1);
            bindRemoveButtons(rowsContainer.lastElementChild);
            updateTotals();
        });
    }

    updateTotals();
})();
