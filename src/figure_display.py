"""
Exibicao de figuras matplotlib dentro e fora do notebook.

Dentro do Jupyter usa o ``display`` do IPython (renderiza a figura);
fora dele apenas fecha/ignora, para que o mesmo codigo rode em script.
"""

from __future__ import annotations


def mostrar(figura, fechar: bool = False):
    """Mostra ``figura`` no notebook (ou ignora, fora dele)."""
    exibiu = False
    try:
        from IPython.display import display  # type: ignore

        display(figura)
        exibiu = True
    except Exception:  # pragma: no cover - ambiente sem IPython
        exibiu = False

    if not exibiu:
        try:
            figura.show()
        except Exception:  # pragma: no cover - backend sem janela (Agg)
            pass

    if fechar:
        try:
            import matplotlib.pyplot as plt

            plt.close(figura)
        except Exception:  # pragma: no cover
            pass
    return figura
