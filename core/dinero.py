# core/dinero.py


def pesos(monto) -> str:
    """15000 → $15.000"""
    entero = int(monto or 0)
    signo = "−" if entero < 0 else ""
    return f"{signo}${abs(entero):,}".replace(",", ".")
