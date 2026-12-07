from setuptools import find_namespace_packages, setup

setup(
    name="cli-anything-uma",
    version="0.1.0",
    description="Read-only CLI for the University of Malaga Informatics Moodle",
    long_description=open("README.md", encoding="utf-8").read(),
    long_description_content_type="text/markdown",
    license_files=["LICENSE-CLI-Anything"],
    packages=find_namespace_packages(include=["cli_anything.*"], exclude=["*.tests"]),
    package_data={"cli_anything.uma": ["README.md", "skills/*.md"]},
    python_requires=">=3.11",
    install_requires=[
        "click>=8.1,<9", "requests>=2.32,<3", "beautifulsoup4>=4.12,<5",
        "playwright>=1.49,<2", "prompt-toolkit>=3,<4", "filelock>=3.15,<5",
        "pywin32>=306; sys_platform == 'win32'", "tzdata>=2024.1", "pypdf>=5,<8",
    ],
    extras_require={"test": ["pytest>=8,<10"]},
    entry_points={"console_scripts": [
        "uma=cli_anything.uma.uma_cli:main",
        "cli-anything-uma=cli_anything.uma.uma_cli:main",
    ]},
)
