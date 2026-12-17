"""
Armazenamento e relatorios das medidas de RF.

Arquivos gerados:
  data/SA/<label>_<timestamp>.csv      frequencia x potencia (ultimo, max-hold, min-hold, media)
  data/VSWR/<label>_<timestamp>.csv    frequencia x VSWR x perda de retorno
  data/S21/<label>_<timestamp>.csv     frequencia x magnitude x fase
  data/YFACTOR/<label>_<timestamp>.csv frequencia x potencia quente/fria x Y x T_sys x NF
  data/CAT/<label>_<timestamp>.json    metadados da medida + relatorio do roteiro
"""

import csv
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from .measurements import (
        S21Result,
        SpectrumResult,
        VSWRResult,
        VSWRTraceResult,
        YFactorResult,
    )
except ImportError:  # execucao como script
    from src.measurements import (
        S21Result,
        SpectrumResult,
        VSWRResult,
        VSWRTraceResult,
        YFactorResult,
    )

logger = logging.getLogger(__name__)

_TYPE_MAP = {
    "SA": "SA",
    "SPECTRUM": "SA",
    "VSWR": "VSWR",
    "S21": "S21",
    "CAT": "CAT",
    "YFACTOR": "YFACTOR",
    "NOISE": "YFACTOR",
}


class MeasurementDatabase:
    """Grava medidas em CSV e metadados em JSON."""

    def __init__(self, base_data_dir: str = "data"):
        self.base_data_dir = Path(base_data_dir)
        self.base_data_dir.mkdir(parents=True, exist_ok=True)

    # -- utilitarios -------------------------------------------------------
    def _get_subdirectory(self, measurement_type: str) -> Path:
        subdir = _TYPE_MAP.get(measurement_type.upper(), measurement_type)
        path = self.base_data_dir / subdir
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _generate_filename(self, label: str | None = None, suffix: str = "csv") -> str:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        prefix = ""
        if label:
            prefix = "".join(c if c.isalnum() or c in "-_" else "_" for c in label)
            prefix += "_"
        return f"{prefix}{timestamp}.{suffix}"

    def _unique_path(self, subdir: Path, label: str | None, suffix: str) -> Path:
        """Evita sobrescrever medidas feitas no mesmo segundo."""
        path = subdir / self._generate_filename(label, suffix)
        counter = 1
        while path.exists():
            stem = path.stem
            base = stem.rsplit("_", 1)[0] if counter > 1 else stem
            path = subdir / f"{base}_{counter:02d}.{suffix}"
            counter += 1
        return path

    def _write_metadata(
        self,
        csv_path: Path,
        label: str | None,
        measurement_type: str,
        metadata: dict[str, Any] | None,
    ) -> None:
        payload = {
            "label": label,
            "measurement_type": measurement_type,
            "created": datetime.now().isoformat(timespec="seconds"),
            "data_file": csv_path.name,
        }
        if metadata:
            payload.update(metadata)
        json_path = csv_path.with_suffix(".json")
        try:
            with open(json_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
        except OSError as exc:  # pragma: no cover
            logger.warning("Falha ao gravar metadados %s: %s", json_path, exc)

    # -- gravacao ----------------------------------------------------------
    def save_vswr_results(
        self,
        results: list[VSWRResult],
        label: str | None = None,
        filename: str | None = None,
    ) -> bool:
        subdir = self._get_subdirectory("VSWR")
        filepath = (
            subdir / filename if filename else self._unique_path(subdir, label, "csv")
        )
        try:
            with open(filepath, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    ["Frequency (Hz)", "VSWR", "Return Loss (dB)", "Timestamp"]
                )
                for result in results:
                    writer.writerow(
                        [
                            result.frequency_hz,
                            result.vswr,
                            result.return_loss_db,
                            datetime.fromtimestamp(result.timestamp).isoformat(
                                timespec="seconds"
                            ),
                        ]
                    )
            logger.info("VSWR salvo em %s", filepath)
            return True
        except OSError as exc:
            logger.error("Falha ao salvar VSWR: %s", exc)
            return False

    def save_vswr_trace_results(
        self,
        result: VSWRTraceResult,
        label: str | None = None,
        filename: str | None = None,
        measurement_type: str = "VSWR",
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        subdir = self._get_subdirectory(measurement_type)
        filepath = (
            subdir / filename if filename else self._unique_path(subdir, label, "csv")
        )
        try:
            with open(filepath, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["Frequency (Hz)", "VSWR", "Return Loss (dB)"])
                for freq, vswr, ret_loss in zip(
                    result.frequencies, result.vswr, result.return_loss_db
                ):
                    writer.writerow([freq, vswr, ret_loss])
            self._write_metadata(filepath, label, measurement_type, metadata)
            logger.info("Traco de VSWR salvo em %s", filepath)
            return True
        except OSError as exc:
            logger.error("Falha ao salvar traco de VSWR: %s", exc)
            return False

    def save_s21_results(
        self,
        results: list[S21Result],
        label: str | None = None,
        filename: str | None = None,
    ) -> bool:
        subdir = self._get_subdirectory("S21")
        filepath = (
            subdir / filename if filename else self._unique_path(subdir, label, "csv")
        )
        try:
            with open(filepath, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    ["Frequency (Hz)", "Magnitude (dB)", "Phase (deg)", "Timestamp"]
                )
                for result in results:
                    writer.writerow(
                        [
                            result.frequency_hz,
                            result.magnitude_db,
                            result.phase_deg,
                            datetime.fromtimestamp(result.timestamp).isoformat(
                                timespec="seconds"
                            ),
                        ]
                    )
            logger.info("S21 salvo em %s", filepath)
            return True
        except OSError as exc:
            logger.error("Falha ao salvar S21: %s", exc)
            return False

    def save_spectrum_results(
        self,
        result: SpectrumResult,
        label: str | None = None,
        filename: str | None = None,
        measurement_type: str = "SA",
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        subdir = self._get_subdirectory(measurement_type)
        filepath = (
            subdir / filename if filename else self._unique_path(subdir, label, "csv")
        )
        try:
            with open(filepath, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "Frequency (Hz)",
                        "Power (dBm)",
                        "Max Hold (dBm)",
                        "Min Hold (dBm)",
                        "Mean (dBm)",
                    ]
                )
                max_hold = result.max_hold_dbm or result.power_dbm
                min_hold = result.min_hold_dbm or result.power_dbm
                mean = result.mean_dbm or result.power_dbm
                for freq, power, peak, floor, average in zip(
                    result.frequencies, result.power_dbm, max_hold, min_hold, mean
                ):
                    writer.writerow([freq, power, peak, floor, average])
            self._write_metadata(filepath, label, measurement_type, metadata)
            logger.info("Espectro salvo em %s", filepath)
            return True
        except OSError as exc:
            logger.error("Falha ao salvar espectro: %s", exc)
            return False

    def save_yfactor_results(
        self,
        result: YFactorResult,
        label: str | None = None,
        filename: str | None = None,
        measurement_type: str = "YFACTOR",
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        """Grava a curva de ruido (Y-factor) em CSV + metadados JSON."""
        subdir = self._get_subdirectory(measurement_type)
        filepath = (
            subdir / filename if filename else self._unique_path(subdir, label, "csv")
        )
        try:
            with open(filepath, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "Frequency (Hz)",
                        "Hot (dBm)",
                        "Cold (dBm)",
                        "Y (dB)",
                        "Excess Temp (K)",
                        "System Temp (K)",
                        "Noise Figure (dB)",
                    ]
                )
                for row in zip(
                    result.frequencies,
                    result.hot_dbm,
                    result.cold_dbm,
                    result.y_db,
                    result.excess_temp_k,
                    result.system_temp_k,
                    result.noise_figure_db,
                ):
                    writer.writerow(list(row))
            self._write_metadata(filepath, label, measurement_type, metadata)
            logger.info("Y-factor salvo em %s", filepath)
            return True
        except OSError as exc:
            logger.error("Falha ao salvar Y-factor: %s", exc)
            return False

    def save_test_report(
        self,
        test_name: str,
        measurements: dict[str, Any],
        label: str | None = None,
        filename: str | None = None,
    ) -> bool:
        subdir = self._get_subdirectory("CAT")
        filepath = (
            subdir / filename
            if filename
            else self._unique_path(subdir, label or test_name, "json")
        )
        report = {
            "test_name": test_name,
            "label": label,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "measurements": measurements,
        }
        try:
            with open(filepath, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=2, ensure_ascii=False)
            logger.info("Relatorio salvo em %s", filepath)
            return True
        except OSError as exc:
            logger.error("Falha ao salvar relatorio: %s", exc)
            return False

    # -- leitura -----------------------------------------------------------
    def load_spectrum(self, filepath: str) -> dict[str, list[float]]:
        """Le um CSV de espectro de volta para arrays."""
        data: dict[str, list[float]] = {}
        with open(filepath, "r", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                for key, value in row.items():
                    if key is None:
                        continue
                    try:
                        data.setdefault(key, []).append(float(value))
                    except (TypeError, ValueError):
                        pass
        return data


class MeasurementReporter:
    """Resumos e relatorios textuais."""

    @staticmethod
    def vswr_summary(results: list[VSWRResult]) -> dict[str, Any]:
        if not results:
            return {}
        vswr_values = [r.vswr for r in results]
        return_loss = [r.return_loss_db for r in results]
        return {
            "count": len(results),
            "vswr_min": min(vswr_values),
            "vswr_max": max(vswr_values),
            "vswr_avg": sum(vswr_values) / len(vswr_values),
            "return_loss_min_db": min(return_loss),
            "return_loss_max_db": max(return_loss),
            "return_loss_avg_db": sum(return_loss) / len(return_loss),
        }

    @staticmethod
    def vswr_trace_summary(result: VSWRTraceResult) -> dict[str, Any]:
        if not result or not result.vswr:
            return {}
        return {
            "start_freq_hz": result.frequencies[0],
            "stop_freq_hz": result.frequencies[-1],
            "num_points": len(result.frequencies),
            "max_vswr": result.max_vswr,
            "freq_at_max_vswr_hz": result.freq_at_max_vswr_hz,
            "mean_vswr": result.mean_vswr,
            "min_return_loss_db": result.min_return_loss_db,
            "sweep_count": result.sweep_count,
            "duration_sec": result.duration_sec,
            "acquisition_time_s": result.acquisition_time_s,
        }

    @staticmethod
    def s21_summary(results: list[S21Result]) -> dict[str, Any]:
        if not results:
            return {}
        magnitudes = [r.magnitude_db for r in results]
        phases = [r.phase_deg for r in results]
        return {
            "count": len(results),
            "magnitude_min_db": min(magnitudes),
            "magnitude_max_db": max(magnitudes),
            "magnitude_avg_db": sum(magnitudes) / len(magnitudes),
            "phase_min_deg": min(phases),
            "phase_max_deg": max(phases),
            "phase_avg_deg": sum(phases) / len(phases),
        }

    @staticmethod
    def spectrum_summary(result: SpectrumResult) -> dict[str, Any]:
        if not result or not result.power_dbm:
            return {}
        trace = result.max_hold_dbm or result.power_dbm
        peak_freq, peak_power = result.peak()
        return {
            "start_freq_hz": result.frequencies[0],
            "stop_freq_hz": result.frequencies[-1],
            "num_points": len(result.frequencies),
            "rbw_hz": result.rbw_hz,
            "detector_mode": result.detector_mode,
            "power_min_dbm": min(trace),
            "power_max_dbm": peak_power,
            "peak_freq_hz": peak_freq,
            "power_avg_dbm": sum(result.mean_dbm or result.power_dbm)
            / len(result.frequencies),
            "sweep_count": result.sweep_count,
            "duration_sec": result.duration_sec,
            "acquisition_time_s": result.acquisition_time_s,
        }

    @staticmethod
    def format_report_text(test_name: str, measurements: dict[str, Any]) -> str:
        lines = [
            "=" * 60,
            f"Test Report: {test_name}",
            f"Date: {datetime.now().isoformat(timespec='seconds')}",
            "=" * 60,
            "",
        ]
        for key, value in measurements.items():
            lines.append(f"{key}:")
            if isinstance(value, dict):
                for sub_key, sub_value in value.items():
                    if isinstance(sub_value, float):
                        lines.append(f"  {sub_key}: {sub_value:.6f}")
                    else:
                        lines.append(f"  {sub_key}: {sub_value}")
            else:
                lines.append(f"  {value}")
            lines.append("")
        return "\n".join(lines)
