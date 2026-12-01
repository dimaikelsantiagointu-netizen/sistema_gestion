from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django import template


register = template.Library()


@register.filter
def moneda_factura(value):
    if value in (None, ''):
        value = Decimal('0.00')
    try:
        amount = Decimal(str(value)).quantize(
            Decimal('0.01'),
            rounding=ROUND_HALF_UP,
        )
    except (InvalidOperation, TypeError, ValueError):
        return value

    formatted = f'{abs(amount):,.2f}'
    integer_part, decimal_part = formatted.split('.')
    integer_part = integer_part.replace(',', '.')
    sign = '-' if amount < 0 else ''
    return f'{sign}{integer_part},{decimal_part}'
