"""
Exibicao de figuras matplotlib dentro e fora do notebook.

Dentro do Jupyter usa o ``display`` do IPython (renderiza a figura);
fora dele apenas fecha/ignora, para que o mesmo codigo rode em script.

Por que fechar a figura por padrao?
O backend ``inline`` do Jupyter tambem desenha, **no fim da celula**, toda
figura que continuar aberta. Chamar ``display(figura)`` sem fecha-la produzia
a mesma imagem 2x-3x no notebook (uma do ``display``, outra do ``flush`` do
backend e, quando ``mostrar(...)`` era a ultima expressao da celula, uma
terceira do valor de retorno). Fechando logo apos exibir, e devolvendo
``None``, cada figura aparece uma unica vez.
"""

from __future__ import annotations


def mostrar(figura, fechar: bool = True):
    """Mostra ``figura`` no notebook (ou ignora, fora dele) e fecha.

    Devolve ``None`` de proposito: se a chamada for a ultima expressao da
    celula, o Jupyter nao reexibe a figura como valor de retorno.
    """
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
