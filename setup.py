from setuptools import setup, find_packages

with open('requirements.txt', encoding='utf-8') as requirements_file:
    install_requirements = [
        line.strip()
        for line in requirements_file
        if line.strip() and not line.strip().startswith('#')
    ]

setup(
    name="yootto",
    version="0.2.0",
    description="yootto(ヨーッと) is tiny YouTube Music unofficial uploader",
    author="yanoshi",
    author_email="",
    url="https://github.com/yanoshi/yootto",
    packages=find_packages(exclude=("tests", "tests.*")),
    install_requires=install_requirements,
    python_requires='>=3.10',
    entry_points={
        "console_scripts": [
            "yootto=yootto.core:main",
        ]
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
    ]
)
