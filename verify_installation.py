"""
Verification script for Confluence Knowledge Base QA installation.
Checks all dependencies, imports, configuration, and GitHub Copilot CLI setup.
"""
import sys
import os
import subprocess
from pathlib import Path


def print_header(text):
    """Print a section header."""
    print("\n" + "=" * 70)
    print(f"  {text}")
    print("=" * 70)


def print_status(message, status):
    """Print a status message with indicator."""
    if status == "OK":
        print(f"[OK]    {message}")
    elif status == "FAIL":
        print(f"[FAIL]  {message}")
    elif status == "WARN":
        print(f"[WARN]  {message}")
    elif status == "CHECK":
        print(f"[CHECK] {message}")
    else:
        print(f"        {message}")


def check_python_version():
    """Check if Python version meets requirements."""
    print_header("Python Version Check")
    version = sys.version_info
    version_str = f"{version.major}.{version.minor}.{version.micro}"
    
    if version.major == 3 and version.minor >= 9:
        print_status(f"Python {version_str} (meets requirement: >=3.9)", "OK")
        return True
    else:
        print_status(f"Python {version_str} (requires: >=3.9)", "FAIL")
        return False


def check_package_imports():
    """Check if all required packages can be imported."""
    print_header("Package Import Check")
    
    packages = {
        "fastapi": "FastAPI web framework",
        "uvicorn": "ASGI server",
        "pydantic": "Data validation",
        "streamlit": "Frontend framework",
        "requests": "HTTP library",
        "bs4": "BeautifulSoup HTML parser",
        "langchain": "LangChain framework",
        "langchain_community": "LangChain community",
        "dotenv": "Environment variables",
        "atlassian": "Atlassian API client",
    }
    
    all_success = True
    for package, description in packages.items():
        try:
            __import__(package)
            print_status(f"{package:25s} - {description}", "OK")
        except ImportError as e:
            print_status(f"{package:25s} - {description} (MISSING)", "FAIL")
            all_success = False
    
    return all_success


def check_source_modules():
    """Check if source code modules can be imported."""
    print_header("Source Code Module Check")
    
    modules = [
        ("src.config.settings", "Configuration settings"),
        ("src.agent.confluence_retriever", "Confluence retriever"),
        ("src.api.main", "FastAPI application"),
        ("src.frontend.app", "Streamlit frontend"),
    ]
    
    all_success = True
    for module, description in modules:
        try:
            __import__(module)
            print_status(f"{module:35s} - {description}", "OK")
        except ImportError as e:
            print_status(f"{module:35s} - {description} (MISSING)", "FAIL")
            print_status(f"  Error: {str(e)}", "")
            all_success = False
    
    return all_success


def check_env_file():
    """Check if .env file exists and has required variables."""
    print_header("Environment Configuration Check")
    
    env_path = Path(".env")
    if not env_path.exists():
        print_status(".env file not found", "FAIL")
        print_status("Run: python setup_env.py", "")
        return False
    
    print_status(".env file exists", "OK")
    
    # Check for required variables
    required_vars = [
        "ATLASSIAN_URL",
        "ATLASSIAN_USERNAME",
        "ATLASSIAN_API_TOKEN",
    ]
    
    with open(env_path, "r", encoding="utf-8") as f:
        content = f.read()
    
    all_found = True
    for var in required_vars:
        if var in content:
            # Check if it has a value (not just placeholder)
            for line in content.split("\n"):
                if line.startswith(var):
                    value = line.split("=", 1)[1].strip() if "=" in line else ""
                    if value and "your-" not in value.lower() and "domain.com" not in value:
                        print_status(f"{var:25s} is configured", "OK")
                    else:
                        print_status(f"{var:25s} needs configuration", "WARN")
                        all_found = False
                    break
        else:
            print_status(f"{var:25s} is missing", "FAIL")
            all_found = False
    
    return all_found


def check_github_copilot():
    """Check if GitHub Copilot CLI is available."""
    print_header("GitHub Copilot CLI Check")
    
    # Check if gh is installed
    try:
        result = subprocess.run(
            ["gh", "--version"],
            capture_output=True,
            text=True,
            timeout=5
        )
        if result.returncode == 0:
            version = result.stdout.split("\n")[0] if result.stdout else "unknown"
            print_status(f"GitHub CLI installed: {version}", "OK")
        else:
            print_status("GitHub CLI not found", "FAIL")
            return False
    except (subprocess.TimeoutExpired, FileNotFoundError):
        print_status("GitHub CLI not found", "FAIL")
        print_status("Install from: https://cli.github.com/", "")
        return False
    
    # Check if copilot extension is installed
    try:
        result = subprocess.run(
            ["gh", "extension", "list"],
            capture_output=True,
            text=True,
            timeout=5
        )
        if "gh-copilot" in result.stdout:
            print_status("GitHub Copilot extension installed", "OK")
        else:
            print_status("GitHub Copilot extension not installed", "FAIL")
            print_status("Install with: gh extension install github/gh-copilot", "")
            return False
    except subprocess.TimeoutExpired:
        print_status("Could not check Copilot extension (timeout)", "WARN")
        return False
    
    # Check if copilot command works
    # Note: 'copilot' command may not be in PATH even with gh-copilot installed
    # It's typically accessed via 'gh copilot' instead
    try:
        # Try direct copilot command first
        result = subprocess.run(
            ["copilot", "--version"],
            capture_output=True,
            text=True,
            timeout=10
        )
        if result.returncode == 0:
            print_status("GitHub Copilot CLI is functional (copilot command)", "OK")
            return True
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass  # Try alternative method
    
    # Try gh copilot as alternative
    try:
        result = subprocess.run(
            ["gh", "copilot", "--version"],
            capture_output=True,
            text=True,
            timeout=10
        )
        if result.returncode == 0:
            print_status("GitHub Copilot CLI is functional (gh copilot command)", "OK")
            print_status("Note: Use 'gh copilot' command format", "")
            return True
        else:
            print_status("GitHub Copilot CLI test failed", "WARN")
            print_status("Try: gh auth refresh", "")
            return False
    except (subprocess.TimeoutExpired, FileNotFoundError):
        print_status("GitHub Copilot CLI not responding", "WARN")
        print_status("This may be normal - extension is installed but 'copilot' not in PATH", "")
        print_status("The app uses subprocess with full 'gh copilot' command", "")
        return True  # Don't fail if extension is installed


def check_file_structure():
    """Check if required files and directories exist."""
    print_header("Project Structure Check")
    
    required_items = [
        ("src/", "Source code directory", True),
        ("src/api/", "API module directory", True),
        ("src/agent/", "Agent module directory", True),
        ("src/frontend/", "Frontend module directory", True),
        ("src/config/", "Config module directory", True),
        ("tests/", "Tests directory", True),
        ("pyproject.toml", "Project configuration", False),
        ("requirements.txt", "Requirements file", False),
        ("README.md", "Documentation", False),
    ]
    
    all_exist = True
    for item, description, is_dir in required_items:
        path = Path(item)
        if path.exists():
            print_status(f"{item:25s} - {description}", "OK")
        else:
            print_status(f"{item:25s} - {description} (MISSING)", "FAIL")
            all_exist = False
    
    return all_exist

def print_optional_ml_hint():
    """Print a short hint about optional ML extras.
    This is useful on systems where `sentence-transformers` is not installed.
    """
    print_header("Optional ML Extras")
    print_status("sentence-transformers is required for hybrid semantic ranking", "CHECK")
    print_status("This project requires 64-bit Python for the full feature set (Streamlit + sentence-transformers)", "CHECK")
    print_status("On 64-bit: pip install -e .", "CHECK")
    print_status("If you see build failures on 32-bit, switch to a 64-bit interpreter or use conda", "CHECK")
    return True

def print_summary(results):
    """Print summary of all checks."""
    print_header("Installation Verification Summary")
    
    total = len(results)
    passed = sum(results.values())
    failed = total - passed
    
    print(f"\nTotal Checks: {total}")
    print(f"Passed:       {passed}")
    print(f"Failed:       {failed}")
    
    if failed == 0:
        print("\n[OK] All checks passed! Installation is complete.")
        print("\nNext steps:")
        print("  1. Configure .env file with your credentials")
        print("  2. Start backend:  python -m uvicorn src.api.main:app --port 8000")
        print("  3. Start frontend: streamlit run src/frontend/app.py --server.port 8502")
    else:
        print("\n[WARN] Some checks failed. Please review the issues above.")
        print("\nCommon fixes:")
        print("  - Missing packages: pip install -e .")
        print("  - Missing .env:     python setup_env.py")
        print("  - Copilot issues:   gh auth refresh")

def main():
    """Main verification function."""
    print("\n" + "=" * 70)
    print("  Confluence Knowledge Base QA - Installation Verification")
    print("=" * 70)
    print("\nThis script verifies that all dependencies and configurations")
    print("are properly set up for the Confluence Knowledge Base QA application.")
    
    results = {
        "python_version": check_python_version(),
        "package_imports": check_package_imports(),
        "source_modules": check_source_modules(),
        "env_file": check_env_file(),
        "github_copilot": check_github_copilot(),
        "file_structure": check_file_structure(),
        "optional_ml": print_optional_ml_hint()
    }
    
    print_summary(results)
    
    # Exit with appropriate code
    if all(results.values()):
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
