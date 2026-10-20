"""
RF Receiver Test Automation Package

Modules for SCPI communication, measurements, data storage, and test suites
for Keysight FieldFox N9912A spectrum analyzer.
"""

from .scpi_client import SCPIClient, SCPIConfig, SCPICommandBuilder
from .measurements import Measurements, MeasurementConfig, DetectorMode
from .measurements import VSWRResult, S21Result, SpectrumResult
from .data_storage import MeasurementDatabase, MeasurementReporter
from .test_suite import RFReceiverTestSuite, create_default_test_suite

__version__ = "1.1.0"
__all__ = [
    "SCPIClient",
    "SCPIConfig",
    "SCPICommandBuilder",
    "Measurements",
    "MeasurementConfig",
    "DetectorMode",
    "VSWRResult",
    "S21Result",
    "SpectrumResult",
    "MeasurementDatabase",
    "MeasurementReporter",
    "RFReceiverTestSuite",
    "create_default_test_suite",
]
