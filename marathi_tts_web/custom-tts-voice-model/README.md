# Custom TTS Voice Model (Piper Stotra Pipeline)

Dataset preparation, verse alignment, quality validation, and Piper VITS fine-tuning pipeline for Marathi and Sanskrit stotra recordings (`FEAT-50`).

## Project Structure

```text
custom-tts-voice-model/
├── data/
│   ├── raw/                        # Raw audio recordings and transcripts
│   └── processed/                  # Normalized WAV segments and Piper dataset output
├── notebooks/
│   └── data_exploration.ipynb      # Optional Jupyter notebook for waveform/MFCC inspection
├── scripts/
│   ├── run_pipeline.py             # End-to-end orchestrator (preprocess → align → validate → config)
│   ├── preprocess_audio.py         # Resample to 22050 Hz mono WAV and split on verse silences
│   ├── align_transcript.py         # Align Devanagari shlokas/verses to segmented WAVs
│   ├── validate_dataset.py         # Check SNR, silence ratios, and segment durations
│   ├── generate_piper_config.py    # Export Piper-compatible training dataset & config.json
│   └── train_piper.py              # Fine-tune Piper VITS checkpoint (local GPU or Google Colab)
├── requirements.txt                # Pinned Python dependencies for dataset preparation
├── setup.py                        # Package metadata
└── README.md
```

## Quick Start

1. Install pipeline dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Run the end-to-end dataset pipeline on a folder of audio + transcript pairs:
   ```bash
   python scripts/run_pipeline.py --recordings ../../recordings --output data/piper_dataset
   ```

3. Fine-tune Piper VITS (locally with GPU or on Google Colab):
   ```bash
   python scripts/train_piper.py --dataset data/piper_dataset --epochs 1000
   ```

## License

MIT License — see the repository root `LICENSE` file for details.
