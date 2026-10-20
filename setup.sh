#!/bin/bash

# Setup script for RF Receiver Test Automation
# Creates local Python virtual environment with all dependencies

set -e

echo "╔════════════════════════════════════════════════════════════╗"
echo "║  RF Receiver Test Automation - Setup Script               ║"
echo "╚════════════════════════════════════════════════════════════╝"
echo ""

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"

echo "📁 Working directory: $SCRIPT_DIR"
echo ""

# Check Python version
echo "🔍 Checking Python version..."
PYTHON_VERSION=$(python --version 2>&1 | awk '{print $2}')
echo "   Python version: $PYTHON_VERSION"

if ! python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)"; then
    echo "❌ Error: Python 3.8 or higher required"
    exit 1
fi

echo "   ✓ Python version OK"
echo ""

# Create virtual environment
if [ -d "$VENV_DIR" ]; then
    echo "⚠️  Virtual environment already exists at $VENV_DIR"
    read -p "   Do you want to recreate it? (y/N): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        echo "🗑️  Removing existing environment..."
        rm -rf "$VENV_DIR"
    else
        echo "Using existing environment"
    fi
fi

if [ ! -d "$VENV_DIR" ]; then
    echo "📦 Creating virtual environment..."
    python -m venv "$VENV_DIR"
    echo "   ✓ Virtual environment created"
fi

echo ""

# Activate virtual environment
echo "🔌 Activating virtual environment..."
source "$VENV_DIR/bin/activate"
echo "   ✓ Virtual environment activated"
echo ""

# Upgrade pip
echo "📦 Upgrading pip..."
pip install --upgrade pip setuptools wheel > /dev/null 2>&1
echo "   ✓ pip upgraded"
echo ""

# Install requirements
echo "📦 Installing dependencies from requirements.txt..."
echo "   This may take a few minutes..."
pip install -r "$SCRIPT_DIR/requirements.txt"
echo "   ✓ Dependencies installed"
echo ""

# Install Jupyter kernels
echo "🧪 Installing Jupyter kernels..."
python -m ipykernel install --user --name receiver --display-name "RF Receiver (Python)" > /dev/null 2>&1
echo "   ✓ Jupyter kernel installed"
echo ""

# Verify installation
echo "✅ Verifying installation..."
python -c "import socket, logging, sys; print(f'   ✓ Python {sys.version.split()[0]}'); print(f'   ✓ socket (built-in)'); print(f'   ✓ logging (built-in)')"
python -c "import matplotlib; print('   ✓ matplotlib')" 2>/dev/null || echo "   ⚠ matplotlib (optional)"
python -c "import jupyter; print('   ✓ jupyter')" 2>/dev/null || echo "   ⚠ jupyter (optional)"
python -c "import ipython; print('   ✓ ipython')" 2>/dev/null || echo "   ⚠ ipython (optional)"
echo ""

echo "╔════════════════════════════════════════════════════════════╗"
echo "║  ✨ Setup Complete!                                        ║"
echo "╚════════════════════════════════════════════════════════════╝"
echo ""

echo "📝 Next Steps:"
echo ""
echo "1. Activate the environment (if not already active):"
echo "   source .venv/bin/activate"
echo ""
echo "2. List the campaign steps:"
echo "   python -m src.main --list"
echo ""
echo "3. Run the campaign (hardware, com pausa entre etapas):"
echo "   python -m src.main"
echo ""
echo "4. Sem hardware (simulador):"
echo "   python -m src.main --simulate --no-pause"
echo ""
echo "5. Notebooks:"
echo "   notebooks/uirapuru_receiver_tests.ipynb  (execucao etapa a etapa)"
echo "   notebooks/uirapuru_panel.ipynb           (painel grafico)"
echo "   notebooks/uirapuru_campaign_report.ipynb (relatorio dos dados gravados)"
echo ""
echo "6. Run tests:"
echo "   .venv/bin/python -m pytest src/test_measurements.py -q"
echo ""
echo "Environment location: $VENV_DIR"
echo "Kernel name: receiver"
echo ""