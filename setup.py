from setuptools import setup, find_namespace_packages

setup(
    name="chinatravel",
    version="1.0.0",
    packages=find_namespace_packages(include=["chinatravel", "chinatravel.*"]),
    package_data={"": ["*.json", "*.md", "default_splits/*.txt", "plan_for_check/*.json"]},
    python_requires=">=3.9",
)
