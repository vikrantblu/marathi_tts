from setuptools import find_packages, setup

setup(
    name="custom-tts-voice-model",
    version="0.2.0",
    author="Marathi TTS Contributors",
    description="Piper TTS dataset preprocessing, verse alignment, and fine-tuning pipeline for Marathi/Sanskrit stotras.",
    packages=find_packages(),
    install_requires=[
        "numpy==2.2.6",
        "librosa==0.11.0",
        "soundfile==0.14.0",
        "pydub==0.25.1",
    ],
    classifiers=[
        "Programming Language :: Python :: 3",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
    ],
    python_requires=">=3.10",
)
