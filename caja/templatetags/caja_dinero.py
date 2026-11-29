from django import template

from caja.operaciones import dinero


register = template.Library()


@register.filter
def usd(centavos):
    if centavos is None:
        return '—'
    signo = '-' if centavos < 0 else ''
    return f'{signo}${dinero(abs(centavos))}'
