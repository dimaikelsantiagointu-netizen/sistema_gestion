(function () {
    const form = document.getElementById('factura-form');
    const rowsContainer = document.getElementById('item-forms');
    const totalForms = form && form.querySelector('#id_items-TOTAL_FORMS');
    if (!form || !rowsContainer || !totalForms) return;

    const emptyTemplate = document.getElementById('empty-item-template');
    const addButton = document.getElementById('add-item');
    const maxForms = Number(
        form.querySelector('#id_items-MAX_NUM_FORMS')?.value || 15
    );
    const receiptToggle = form.querySelector('#id_tiene_recibo');
    const receiptChoiceButtons = form.querySelectorAll('[data-tiene-recibo]');
    const receiptOptions = document.getElementById('receipt-options');
    const receiptField = form.querySelector('#id_recibo_pago');
    const receiptSourceNotice = document.getElementById('receipt-source-notice');
    const catalogElement = document.getElementById('tipos-items-data');
    const itemCatalog = new Map(
        JSON.parse(catalogElement?.textContent || '[]')
            .map((item) => [String(item.id), item])
    );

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
        const basesPorAlicuota = new Map();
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
            const rate = scaledValue(row.dataset.tasaIva || '16.00', 2);
            if (rate === null) return;
            subtotalCents += lineCents;
            const rateKey = rate.toString();
            basesPorAlicuota.set(
                rateKey,
                (basesPorAlicuota.get(rateKey) || 0n) + lineCents,
            );
            row.querySelector('[data-line-total]').textContent = formatCents(lineCents);
            row.querySelector('[data-line-iva-rate]').textContent =
                etiquetaAlicuota(rate);
        });

        let ivaCents = 0n;
        const resumenPorAlicuota = Array.from(basesPorAlicuota.entries())
            .map(([rateKey, baseCents]) => {
                const rate = BigInt(rateKey);
                const iva = (baseCents * rate + 5000n) / 10000n;
                ivaCents += iva;
                return { rate, baseCents, iva };
            })
            .sort((left, right) => left.rate < right.rate ? -1 : left.rate > right.rate ? 1 : 0);

        const breakdown = document.getElementById('iva-breakdown-preview');
        breakdown.replaceChildren();
        resumenPorAlicuota.forEach(({ rate, baseCents, iva }) => {
            const row = document.createElement('div');
            row.className = 'flex justify-between border-b border-slate-100 py-2 text-xs';
            const label = document.createElement('span');
            label.className = 'font-bold text-slate-500';
            const value = document.createElement('output');
            value.className = 'font-black text-slate-800';
            if (rate === 0n) {
                label.textContent = 'Monto exento (0%)';
                value.textContent = formatCents(baseCents);
            } else {
                label.textContent = `IVA ${etiquetaAlicuota(rate)}`;
                value.textContent = formatCents(iva);
            }
            row.append(label, value);
            breakdown.append(row);
        });
        const tasasGravadas = resumenPorAlicuota.filter(({ rate }) => rate !== 0n);
        document.getElementById('iva-total-row').hidden = tasasGravadas.length > 1;
        document.getElementById('subtotal-preview').textContent = formatCents(subtotalCents);
        document.getElementById('iva-preview').textContent = formatCents(ivaCents);
        const totalCents = subtotalCents + ivaCents;
        document.getElementById('total-preview').textContent = formatCents(totalCents);
    }

    function etiquetaAlicuota(rate) {
        const whole = rate / 100n;
        const fraction = (rate % 100n).toString().padStart(2, '0').replace(/0+$/, '');
        const percentage = `${whole}${fraction ? `,${fraction}` : ''}%`;
        if (rate === 0n) return 'Exento (0%)';
        if (rate === 800n) return 'Reducida (8%)';
        if (rate === 1600n) return 'General (16%)';
        return `Adicional (${percentage})`;
    }

    function updateAddButton() {
        if (!addButton) return;
        const activeRows = Array.from(
            rowsContainer.querySelectorAll('[data-item-row]')
        ).filter((row) => {
            const deleteInput = row.querySelector('input[name$="-DELETE"]');
            return !deleteInput || !deleteInput.checked;
        }).length;
        addButton.disabled = activeRows >= maxForms;
        addButton.setAttribute('aria-disabled', String(addButton.disabled));
    }

    function bindCatalogSelections(container) {
        container.querySelectorAll('select[name$="-tipo_item"]').forEach((select) => {
            select.addEventListener('change', () => {
                const row = select.closest('[data-item-row]');
                const tipoItem = itemCatalog.get(select.value);
                const descripcion = row.querySelector('input[name$="-descripcion"]');
                if (tipoItem) {
                    row.dataset.tasaIva = tipoItem.tasa_iva;
                    descripcion.value = tipoItem.nombre;
                } else {
                    row.dataset.tasaIva = '16.00';
                }
                updateTotals();
            });
        });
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
                    updateAddButton();
                    return;
                }

                deleteInput.checked = true;
                row.style.display = 'none';
                updateTotals();
                updateAddButton();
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
    bindCatalogSelections(rowsContainer);
    bindRemoveButtons(rowsContainer);

    if (addButton && emptyTemplate) {
        addButton.addEventListener('click', () => {
            if (addButton.disabled) return;
            const index = Number(totalForms.value);
            const html = emptyTemplate.innerHTML.replace(/__prefix__/g, String(index));
            rowsContainer.insertAdjacentHTML('beforeend', html);
            totalForms.value = String(index + 1);
            bindCatalogSelections(rowsContainer.lastElementChild);
            bindRemoveButtons(rowsContainer.lastElementChild);
            updateTotals();
            updateAddButton();
        });
    }

    updateTotals();
    updateAddButton();
})();
