"""
Notebook Helpers - Funções reutilizáveis para notebooks Jupyter.

Fornece helpers para:
- Setup de ambiente (paths, logging)
- Conexão com FieldFox
- Carregamento de campanhas
- Plotagem de medidas
- Renderização de diagramas Mermaid
- Atualização de widgets
"""

import sys
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List
import json

# Setup de paths
def setup_environment(notebook_name: str = "notebook") -> Dict[str, Path]:
    """
    Configura o ambiente do notebook: paths e logging.
    
    Args:
        notebook_name: Nome do notebook para logging
        
    Returns:
        Dict com paths relevantes (root, src, data, campaigns, notebooks)
        
    Example:
        paths = setup_environment("uirapuru_receiver_tests")
        print(f"Project root: {paths['root']}")
    """
    # Detectar raiz do projeto (uma pasta acima de notebooks/)
    notebook_dir = Path.cwd()
    root_dir = notebook_dir.parent if notebook_dir.name == "notebooks" else notebook_dir
    
    # Adicionar src ao path se não estiver
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
    
    # Configurar logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler(),
        ]
    )
    
    logger = logging.getLogger(f"notebook.{notebook_name}")
    logger.info(f"Environment setup complete. Root: {root_dir}")
    
    # Retornar paths úteis
    return {
        'root': root_dir,
        'src': root_dir / 'src',
        'data': root_dir / 'data',
        'campaigns': root_dir / 'campaigns',
        'notebooks': root_dir / 'notebooks',
    }


def connect_to_instrument(
    host: str = "192.168.1.150",
    port: int = 5025,
    timeout: float = 10.0,
    simulate: bool = False
) -> Optional[Any]:
    """
    Conecta ao FieldFox via SCPI.
    
    Args:
        host: IP do FieldFox
        port: Porta SCPI (padrão 5025)
        timeout: Timeout em segundos
        simulate: Se True, usa simulador ao invés do hardware real
        
    Returns:
        Cliente SCPI ou None se falhar
        
    Example:
        client = connect_to_instrument(simulate=True)
        idn = client.query("*IDN?")
        print(f"Conectado a: {idn}")
    """
    from src.scpi_client import SCPIClient, SCPIConfig
    
    logger = logging.getLogger("notebook.scpi")
    
    try:
        config = SCPIConfig(host=host, port=port, timeout=timeout, simulate=simulate)
        client = SCPIClient(config)
        
        if client.connect():
            idn = client.query("*IDN?")
            logger.info(f"✓ Conectado: {idn}")
            return client
        else:
            logger.error(f"✗ Falha ao conectar em {host}:{port}")
            return None
    except Exception as e:
        logger.error(f"✗ Erro de conexão: {e}")
        return None


def load_campaign(campaign_file: str, paths: Dict[str, Path]) -> Optional[Dict[str, Any]]:
    """
    Carrega arquivo de campanha JSON.
    
    Args:
        campaign_file: Nome ou caminho do arquivo (ex: "uirapuru.json")
        paths: Dict com paths do environment
        
    Returns:
        Dicionário com dados da campanha ou None se falhar
        
    Example:
        campaign = load_campaign("uirapuru.json", paths)
        print(f"Campanha com {len(campaign['steps'])} etapas")
    """
    logger = logging.getLogger("notebook.campaign")
    
    try:
        # Verificar se é caminho absoluto ou relativo
        campaign_path = Path(campaign_file)
        if not campaign_path.is_absolute():
            campaign_path = paths['campaigns'] / campaign_file
        
        if not campaign_path.exists():
            logger.error(f"✗ Arquivo não encontrado: {campaign_path}")
            return None
        
        with open(campaign_path) as f:
            campaign = json.load(f)
        
        logger.info(f"✓ Campanha carregada: {len(campaign.get('steps', []))} etapas")
        return campaign
    
    except Exception as e:
        logger.error(f"✗ Erro ao carregar campanha: {e}")
        return None


def load_parts(paths: Dict[str, Path]) -> Optional[Dict[str, Any]]:
    """
    Carrega catálogo de componentes (data/parts.json).
    
    Args:
        paths: Dict com paths do environment
        
    Returns:
        Dicionário com componentes ou None
        
    Example:
        parts = load_parts(paths)
        print(f"Componentes: {list(parts.keys())}")
    """
    logger = logging.getLogger("notebook.parts")
    
    try:
        parts_file = paths['data'] / 'parts.json'
        
        if not parts_file.exists():
            logger.warning(f"⚠ parts.json não encontrado: {parts_file}")
            return {}
        
        with open(parts_file) as f:
            parts = json.load(f)
        
        logger.info(f"✓ Catálogo carregado: {len(parts)} componentes")
        return parts
    
    except Exception as e:
        logger.error(f"✗ Erro ao carregar parts.json: {e}")
        return {}


def render_layout(layout_str: str, parts: Dict[str, Any]) -> str:
    """
    Converte layout de texto para diagrama Mermaid.
    
    Layout format:
        SA --> CABLE
        CABLE --> FILTER_01
        FILTER_01 --> LOAD50
    
    Args:
        layout_str: String com o layout em formato acima
        parts: Dicionário com informações dos componentes
        
    Returns:
        String com diagrama Mermaid pronto para exibir
        
    Example:
        layout = "SA --> CABLE --> FILTER_01 --> LOAD50"
        mermaid = render_layout(layout, parts)
        # Em notebook: from IPython.display import Markdown; display(Markdown(mermaid))
    """
    logger = logging.getLogger("notebook.layout")
    
    try:
        mermaid_lines = ["```mermaid", "graph LR"]
        
        # Parsear conexões
        connections = layout_str.strip().split('\n')
        for line in connections:
            line = line.strip()
            if '-->' in line:
                parts_list = [p.strip() for p in line.split('-->')]
                for i in range(len(parts_list) - 1):
                    src = parts_list[i]
                    dst = parts_list[i + 1]
                    
                    # Buscar descrição nos parts (fallback ao nome)
                    src_desc = parts.get(src, {}).get('name', src) if isinstance(parts.get(src), dict) else src
                    dst_desc = parts.get(dst, {}).get('name', dst) if isinstance(parts.get(dst), dict) else dst
                    
                    # Sanitizar IDs para Mermaid
                    src_id = src.replace(' ', '_').replace('-', '_')
                    dst_id = dst.replace(' ', '_').replace('-', '_')
                    
                    mermaid_lines.append(f"    {src_id}[\"{src_desc}\"]")
                    mermaid_lines.append(f"    {dst_id}[\"{dst_desc}\"]")
                    mermaid_lines.append(f"    {src_id} --> {dst_id}")
        
        mermaid_lines.append("```")
        logger.info(f"✓ Layout renderizado")
        
        return '\n'.join(mermaid_lines)
    
    except Exception as e:
        logger.error(f"✗ Erro ao renderizar layout: {e}")
        return ""


def plot_measurement(measurement_data: Dict[str, Any], title: str = "") -> None:
    """
    Plota uma medida usando matplotlib (compatível com notebook).
    
    Args:
        measurement_data: Dicionário com dados da medida
                          esperado: {'frequencies': [...], 'power': [...], ...}
        title: Título da figura
        
    Example:
        plot_measurement(result, "Spectrum Analysis - 2.4 GHz")
    """
    try:
        import matplotlib.pyplot as plt
        import numpy as np
        
        logger = logging.getLogger("notebook.plot")
        
        if not measurement_data or 'frequencies' not in measurement_data:
            logger.warning("⚠ Dados de medida incompletos")
            return
        
        freqs = np.array(measurement_data['frequencies'])
        power = np.array(measurement_data.get('power', measurement_data.get('power_dbm', [])))
        
        fig, ax = plt.subplots(figsize=(12, 5))
        ax.plot(freqs / 1e9, power, 'b-', linewidth=1)
        ax.set_xlabel('Frequência (GHz)')
        ax.set_ylabel('Potência (dBm)')
        ax.set_title(title or 'Medida de Espectro')
        ax.grid(True, alpha=0.3)
        
        plt.tight_layout()
        plt.show()
        
        logger.info(f"✓ Figura plotada: {title}")
    
    except Exception as e:
        logger.error(f"✗ Erro ao plotar: {e}")


def save_results(
    data: Dict[str, Any],
    filename: str,
    paths: Dict[str, Path],
    subfolder: str = "SA"
) -> bool:
    """
    Salva resultados em CSV e JSON.
    
    Args:
        data: Dados para salvar
        filename: Nome do arquivo (sem extensão)
        paths: Dict com paths
        subfolder: Subpasta em data/ (SA, CAT, VSWR, etc)
        
    Returns:
        True se sucesso, False se erro
        
    Example:
        save_results(result, "test_01", paths, subfolder="SA")
    """
    try:
        import csv
        
        logger = logging.getLogger("notebook.save")
        
        output_dir = paths['data'] / subfolder
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Salvar JSON
        json_file = output_dir / f"{filename}.json"
        with open(json_file, 'w') as f:
            json.dump(data, f, indent=2, default=str)
        logger.info(f"✓ JSON: {json_file.name}")
        
        # Salvar CSV (se houver dados tabulares)
        if isinstance(data, dict) and 'frequencies' in data:
            csv_file = output_dir / f"{filename}.csv"
            with open(csv_file, 'w', newline='') as f:
                freqs = data.get('frequencies', [])
                power = data.get('power_dbm', [])
                writer = csv.writer(f)
                writer.writerow(['Frequency (Hz)', 'Power (dBm)'])
                for freq, pwr in zip(freqs, power):
                    writer.writerow([freq, pwr])
            logger.info(f"✓ CSV: {csv_file.name}")
        
        return True
    
    except Exception as e:
        logger.error(f"✗ Erro ao salvar: {e}")
        return False


def update_progress(progress_widget, current: int, total: int, status: str = "") -> None:
    """
    Atualiza barra de progresso em widget (ipywidgets).
    
    Args:
        progress_widget: Widget FloatProgress do ipywidgets
        current: Etapa atual
        total: Total de etapas
        status: Texto de status
        
    Example:
        progress = FloatProgress(min=0, max=10, description='Teste:')
        display(progress)
        update_progress(progress, 1, 10, "Iniciando...")
    """
    try:
        progress_widget.value = current
        progress_widget.max = total
        progress_widget.description = status if status else f"Etapa {current}/{total}"
    except Exception as e:
        logger = logging.getLogger("notebook.progress")
        logger.error(f"✗ Erro ao atualizar progress: {e}")


def print_section(title: str, level: int = 1) -> None:
    """
    Exibe título de seção formatado.
    
    Args:
        title: Título
        level: Nível (1-3, usa #, ##, ###)
        
    Example:
        print_section("Medidas com NoiseSource", level=1)
    """
    try:
        from IPython.display import display, Markdown
        marker = '#' * level
        display(Markdown(f"{marker} {title}"))
    except ImportError:
        # Fallback: print simples
        marker = '=' * (level * 2)
        print(f"\n{marker} {title} {marker}")


def print_result(status: bool, message: str, details: str = "") -> None:
    """
    Exibe resultado com ícone ✓ ou ✗.
    
    Args:
        status: True = sucesso, False = erro
        message: Mensagem principal
        details: Detalhes adicionais (opcional)
        
    Example:
        print_result(True, "Medida SA concluída", "2 varreduras em 14s")
    """
    try:
        from IPython.display import display, HTML
        icon = "✓" if status else "✗"
        color = "green" if status else "red"
        html = f'<span style="color:{color}; font-size:14px"><b>{icon} {message}</b></span>'
        if details:
            html += f'<br/><span style="color:gray; font-size:12px">{details}</span>'
        display(HTML(html))
    except ImportError:
        # Fallback: print simples
        icon = "✓" if status else "✗"
        print(f"{icon} {message}")
        if details:
            print(f"  → {details}")

