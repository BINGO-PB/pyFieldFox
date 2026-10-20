"""
Standard SA (Spectrum Analysis) test with automatic timing and file organization.
Demonstrates keyword label and save features.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import logging
from datetime import datetime
from unittest.mock import MagicMock, patch

from src.scpi_client import SCPIConfig
from src.measurements import Measurements, MeasurementConfig, DetectorMode, SpectrumResult
from src.data_storage import MeasurementDatabase, MeasurementReporter

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def standard_sa_test(
    label: str = "standard_sa",
    save: bool = True,
    mock_mode: bool = True
):
    """
    Execute standard SA (Spectrum Analysis) test.
    
    Args:
        label: Label for the measurement (used in filename)
        save: Whether to save results
        mock_mode: Use mock data (for testing without hardware)
    """
    
    logger.info("=" * 70)
    logger.info(f"Standard SA Test - {label}")
    logger.info("=" * 70)
    
    # Standard 2.4 GHz ISM band configuration
    config = MeasurementConfig(
        start_freq_hz=2.4e9,
        stop_freq_hz=2.5e9,
        rbw_hz=1e6,        # 1 MHz RBW
        vbw_hz=1e6,        # 1 MHz VBW
        num_points=101,    # 101 points
        detector_mode=DetectorMode.POSITIVE_PEAK
    )
    
    logger.info(f"Frequency Range: {config.start_freq_hz/1e9:.1f} - {config.stop_freq_hz/1e9:.1f} GHz")
    logger.info(f"RBW: {config.rbw_hz/1e6:.1f} MHz")
    logger.info(f"VBW: {config.vbw_hz/1e6:.1f} MHz")
    logger.info(f"Points: {config.num_points}")
    logger.info("")
    
    if mock_mode:
        # Create mock measurements with simulated data
        logger.info("Running in MOCK MODE (simulated data)")
        
        import time
        import math
        
        # Simulate acquisition time
        start_time = time.time()
        time.sleep(0.5)  # Simulate measurement time
        
        # Generate synthetic spectrum data (Gaussian peak)
        freq_step = (config.stop_freq_hz - config.start_freq_hz) / (config.num_points - 1)
        frequencies = [config.start_freq_hz + i * freq_step for i in range(config.num_points)]
        
        # Center frequency
        center_freq = (config.start_freq_hz + config.stop_freq_hz) / 2
        
        # Generate power values with peak at center
        power_values = []
        for freq in frequencies:
            # Gaussian centered at 2.45 GHz with -10 dBm peak
            gauss = -10 - 20 * ((freq - center_freq) / (config.stop_freq_hz - config.start_freq_hz)) ** 2
            # Add noise
            noise = math.sin(freq / 1e9) * 2
            power_values.append(gauss + noise)
        
        result = SpectrumResult(
            frequencies=frequencies,
            power_dbm=power_values,
            rbw_hz=config.rbw_hz,
            detector_mode=config.detector_mode.value,
            timestamp=time.time()
        )
        
        acquisition_time = time.time() - start_time
        
    else:
        # Real hardware connection
        logger.info("Connecting to FieldFox...")
        scpi_config = SCPIConfig(host="192.168.1.100", port=5025, timeout=10.0)
        client = MagicMock()  # Would be real client
        measurements = Measurements(client)
        
        # This would be the real call with hardware
        # For demo, we skip this
        logger.warning("Hardware mode not available in demo")
        return None
    
    # Generate summary
    reporter = MeasurementReporter()
    summary = reporter.spectrum_summary(result)
    
    logger.info("Measurement Results:")
    logger.info(f"  Power Min: {summary['power_min_dbm']:.2f} dBm")
    logger.info(f"  Power Max: {summary['power_max_dbm']:.2f} dBm")
    logger.info(f"  Power Avg: {summary['power_avg_dbm']:.2f} dBm")
    logger.info(f"  Acquisition Time: {acquisition_time:.3f}s")
    logger.info("")
    
    # Save results if requested
    if save:
        logger.info(f"Saving results with label: '{label}'")
        db = MeasurementDatabase("data")
        
        success = db.save_spectrum_results(
            result,
            label=label,
            measurement_type="SA"
        )
        
        if success:
            logger.info("✓ Results saved successfully")
            logger.info(f"  Directory: data/SA/")
            logger.info(f"  File: {label}_*.csv")
        else:
            logger.error("✗ Failed to save results")
        
        # Also save JSON report
        report_data = {
            "measurement_type": "SA",
            "label": label,
            "config": {
                "start_freq_hz": config.start_freq_hz,
                "stop_freq_hz": config.stop_freq_hz,
                "rbw_hz": config.rbw_hz,
                "vbw_hz": config.vbw_hz,
                "num_points": config.num_points,
            },
            "summary": summary,
            "acquisition_time_s": acquisition_time
        }
        
        db.save_test_report(
            "standard_sa",
            report_data,
            label=label
        )
    
    logger.info("=" * 70)
    logger.info("✓ Test completed successfully")
    logger.info("=" * 70)
    
    return result


if __name__ == "__main__":
    # Run standard test with different labels
    print("\n")
    
    # Test 1: Basic standard test
    standard_sa_test(
        label="2p4GHz_ISM",
        save=True,
        mock_mode=True
    )
    
    print("\n")
    
    # Test 2: Another run with different label
    standard_sa_test(
        label="2p4GHz_ISM_REPEAT",
        save=True,
        mock_mode=True
    )
    
    print("\n✅ Directory structure created:")
    print("  data/SA/          - Spectrum Analysis results")
    print("  data/CAT/         - Test reports and catalogs")
