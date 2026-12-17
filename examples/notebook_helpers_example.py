"""
Exemplo de uso dos helpers do notebook.

Este script demonstra como usar os helpers em um script Python
ou notebook Jupyter para executar testes de forma modular.
"""

import sys
from pathlib import Path

# Import dos helpers
sys.path.insert(0, str(Path(__file__).parent.parent))
from src.notebook_helpers import (
    setup_environment,
    connect_to_instrument,
    load_campaign,
    load_parts,
    render_layout,
    save_results,
    print_section,
    print_result,
)

def main():
    """Exemplo de uso completo dos helpers."""
    
    # 1. Setup do ambiente
    print_section("1. Configuração do Ambiente", level=1)
    paths = setup_environment("example")
    print(f"  Raiz: {paths['root']}")
    print(f"  Data: {paths['data']}")
    
    # 2. Carregamento de campanha
    print_section("2. Carregamento de Campanha", level=1)
    campaign = load_campaign("uirapuru_with_noise.json", paths)
    if campaign:
        print(f"  Nome: {campaign['name']}")
        print(f"  Descrição: {campaign['description']}")
        print(f"  Etapas: {len(campaign['steps'])}")
    
    # 3. Carregamento de componentes
    print_section("3. Componentes Disponíveis", level=1)
    parts = load_parts(paths)
    print(f"  Total: {len(parts)} componentes")
    if parts:
        for key in list(parts.keys())[:5]:
            print(f"    - {key}")
    
    # 4. Renderização de layout
    print_section("4. Renderização de Layout", level=1)
    if campaign and 'layout' in campaign:
        layout_str = campaign['layout'].split('\n')[0]  # Primeira linha
        mermaid = render_layout(layout_str, parts or {})
        print("  Diagrama gerado:")
        print(mermaid[:200] + "...")
    
    # 5. Conexão (simulado)
    print_section("5. Conexão com Instrumento", level=1)
    client = connect_to_instrument(simulate=True)
    if client:
        print_result(True, "Conectado com sucesso", "Modo simulado")
    else:
        print_result(False, "Falha na conexão")
    
    # 6. Exemplo de salvamento
    print_section("6. Salvamento de Resultados", level=1)
    example_data = {
        "timestamp": "2026-10-23T12:00:00",
        "tipo": "SA",
        "label": "example_test",
        "frequencies": [1e9, 1.1e9, 1.2e9, 1.3e9],
        "power_dbm": [-50, -48, -52, -51],
    }
    success = save_results(example_data, "example_measurement", paths, subfolder="SA")
    print_result(success, "Resultado salvo", f"Arquivo: data/SA/example_measurement.json")

if __name__ == "__main__":
    main()

