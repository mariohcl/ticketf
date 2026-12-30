from django import template

from core.dinero import pesos as _pesos

register = template.Library()


@register.filter
def pesos(monto):
    return _pesos(monto)
