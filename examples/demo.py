"""
Script de demonstração com mock do FieldFox.
Útil para testes sem equipamento real conectado.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import logging
from unittest.mock import MagicMock, patch
from datetime import datetime

from src.scpi_client import SCPIConfig
from src.test_suite import RFReceiverTestSuite, create_default_test_suite
from src.measurements import VSWRResult, S21Result, SpectrumResult

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def create_mock_measurements():
    """Create mock measurement results for demonstration."""
    
    # Mock VSWR results
    vswr_results = [
        VSWRResult(
            frequency_hz=2.4e9,
            vswr=1.50,
            return_loss_db=16.5,
            timestamp=datetime.now().timestamp()
        ),
        VSWRResult(
            frequency_hz=5.8e9,
            vswr=1.65,
            return_loss_db=14.8,
            timestamp=datetime.now().timestamp()
        ),
    ]
    
    # Mock S21 results
    s21_results = [
        S21Result(
            frequency_hz=2.4e9,
            magnitude_db=-5.2,
            phase_deg=45.0,
            timestamp=datetime.now().timestamp()
        ),
    ]
    
    # Mock Spectrum result
    import math
    frequencies = [2.4e9 + i * 10e6 for i in range(11)]
    power_values = [-30 - 10*math.sin(i/5) for i in range(11)]
    
    spectrum_result = SpectrumResult(
        frequencies=frequencies,
        power_dbm=power_values,
        rbw_hz=1e6,
        detector_mode="POS",
        timestamp=datetime.now().timestamp()
    )
    
    return vswr_results, s21_results, spectrum_result


def run_demo():
    """Run demonstration with mock measurements."""
    
    logger.info("=" * 60)
    logger.info("RF Receiver Test Automation - Demonstração")
    logger.info("=" * 60)
    logger.info("")
    
    # Create mock SCPI client
    scpi_config = SCPIConfig(
        host="192.168.1.100",
        port=5025,
        timeout=10.0
    )
    
    # Patch the connect method to simulate instrument
    with patch('scpi_client.SCPIClient.connect') as mock_connect, \
         patch('scpi_client.SCPIClient.query') as mock_query, \
         patch('scpi_client.SCPIClient.write') as mock_write:
        
        mock_connect.return_value = True
        mock_query.return_value = "Keysight FieldFox N9912A"
        mock_write.return_value = True
        
        # Initialize test suite
        logger.info("Inicializando suite de testes...")
        test_suite = RFReceiverTestSuite(scpi_config)
        
        # Connect to mock instrument
        logger.info("Conectando ao FieldFox (simulado)...")
        if test_suite.connect():
            logger.info("✓ Conectado com sucesso")
        else:
            logger.error("✗ Falha na conexão")
            return 1
        
        try:
            # Get mock results
            vswr_results, s21_results, spectrum_result = create_mock_measurements()
            
            # Simulate test results
            logger.info("\nExecutando medições simuladas...")
            logger.info("-" * 60)
            
            # VSWR test
            logger.info("\n1. Medição VSWR em 2.4 GHz")
            result = vswr_results[0]
            logger.info(f"   Frequência: {result.frequency_hz/1e9:.2f} GHz")
            logger.info(f"   VSWR: {result.vswr:.3f}")
            logger.info(f"   Return Loss: {result.return_loss_db:.2f} dB")
            logger.info(f"   Status: {'✓ PASSOU' if result.vswr < 2.0 else '✗ FALHOU'}")
            
            # VSWR 5.8 GHz
            logger.info("\n2. Medição VSWR em 5.8 GHz")
            result = vswr_results[1]
            logger.info(f"   Frequência: {result.frequency_hz/1e9:.2f} GHz")
            logger.info(f"   VSWR: {result.vswr:.3f}")
            logger.info(f"   Return Loss: {result.return_loss_db:.2f} dB")
            logger.info(f"   Status: {'✓ PASSOU' if result.vswr < 2.0 else '✗ FALHOU'}")
            
            # S21 test
            logger.info("\n3. Medição S21 em 2.4 GHz")
            result = s21_results[0]
            logger.info(f"   Frequência: {result.frequency_hz/1e9:.2f} GHz")
            logger.info(f"   Magnitude: {result.magnitude_db:.2f} dB")
            logger.info(f"   Fase: {result.phase_deg:.1f}°")
            logger.info(f"   Status: {'✓ PASSOU' if -20 < result.magnitude_db < 0 else '✗ FALHOU'}")
            
            # Spectrum test
            logger.info("\n4. Análise de Espectro (2.4 GHz)")
            logger.info(f"   Faixa: {spectrum_result.frequencies[0]/1e9:.2f} - {spectrum_result.frequencies[-1]/1e9:.2f} GHz")
            logger.info(f"   Pontos: {len(spectrum_result.frequencies)}")
            logger.info(f"   Potência Min: {min(spectrum_result.power_dbm):.2f} dBm")
            logger.info(f"   Potência Max: {max(spectrum_result.power_dbm):.2f} dBm")
            logger.info(f"   Potência Média: {sum(spectrum_result.power_dbm)/len(spectrum_result.power_dbm):.2f} dBm")
            
            # Summary
            logger.info("\n" + "=" * 60)
            logger.info("RESUMO DOS TESTES")
            logger.info("=" * 60)
            
            total_tests = 4
            passed_tests = sum([
                vswr_results[0].vswr < 2.0,
                vswr_results[1].vswr < 2.0,
                -20 < s21_results[0].magnitude_db < 0,
                True  # Spectrum test always passes
            ])
            
            logger.info(f"Total de testes: {total_tests}")
            logger.info(f"Testes aprovados: {passed_tests}")
            logger.info(f"Testes reprovados: {total_tests - passed_tests}")
            logger.info(f"Taxa de aprovação: {100*passed_tests/total_tests:.1f}%")
            
            logger.info("\n✓ Demonstração concluída com sucesso!")
            return 0
            
        except Exception as e:
            logger.error(f"Erro durante execução: {e}", exc_info=True)
            return 1
        
        finally:
            test_suite.disconnect()


if __name__ == "__main__":
    import sys
    sys.exit(run_demo())
