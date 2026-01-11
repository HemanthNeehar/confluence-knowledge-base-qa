"""
Check if GitHub Copilot CLI is properly installed and configured.
Run this script to verify your setup before starting the application.
"""
import subprocess
import sys

def check_github_cli():
    """Check if GitHub CLI is installed."""
    try:
        result = subprocess.run(['gh', '--version'], capture_output=True, text=True)
        if result.returncode == 0:
            print("✅ GitHub CLI is installed:")
            print(f"   {result.stdout.strip()}")
            return True
        else:
            print("❌ GitHub CLI is not working properly")
            return False
    except FileNotFoundError:
        print("❌ GitHub CLI (gh) is not installed")
        print("   Install following instructions in website: https://docs.github.com/en/copilot/how-tos/set-up/install-copilot-cli")
        return False

def check_github_auth():
    """Check if user is authenticated with GitHub."""
    try:
        result = subprocess.run(['gh', 'auth', 'status'], capture_output=True, text=True)
        if result.returncode == 0:
            print("✅ GitHub authentication is working")
            return True
        else:
            print("❌ GitHub authentication failed")
            print("   Run: gh auth login")
            return False
    except Exception as e:
        print(f"❌ Error checking GitHub authentication: {e}")
        return False

def check_copilot_extension():
    """Check if Copilot extension is installed."""
    try:
        result = subprocess.run(['gh', 'extension', 'list'], capture_output=True, text=True)
        if 'gh-copilot' in result.stdout:
            print("✅ GitHub Copilot CLI extension is installed")
            return True
        else:
            print("❌ GitHub Copilot CLI extension is not installed")
            print("   Run: gh extension install github/gh-copilot")
            return False
    except Exception as e:
        print(f"❌ Error checking Copilot extension: {e}")
        return False

def check_copilot_functionality():
    """Test basic Copilot functionality."""
    try:
        result = subprocess.run([
            'gh', 'copilot', 'explain',
            'echo hello world'
        ], capture_output=True, text=True, timeout=10)
        
        if result.returncode == 0 and result.stdout.strip():
            print("✅ GitHub Copilot CLI is working properly")
            return True
        else:
            print("❌ GitHub Copilot CLI is not responding correctly")
            print(f"   Error: {result.stderr}")
            return False
    except subprocess.TimeoutExpired:
        print("⚠️  GitHub Copilot CLI is responding slowly (timeout after 10s)")
        return False
    except Exception as e:
        print(f"❌ Error testing Copilot functionality: {e}")
        return False

def main():
    """Run all checks."""
    print("🔍 Checking GitHub Copilot CLI setup...\n")
    
    checks = [
        ("GitHub CLI Installation", check_github_cli),
        ("GitHub Authentication", check_github_auth),
        ("Copilot Extension", check_copilot_extension),
        ("Copilot Functionality", check_copilot_functionality)
    ]
    
    all_passed = True
    
    for check_name, check_func in checks:
        print(f"\n📋 {check_name}:")
        if not check_func():
            all_passed = False
    
    print("\n" + "="*50)
    
    if all_passed:
        print("🎉 All checks passed! Your GitHub Copilot CLI setup is ready.")
        print("\n💡 You can now start the Confluence Knowledge Base QA application:")
        print("   python src/api/main.py")
    else:
        print("❌ Some checks failed. Please fix the issues above before proceeding.")
        print("\n📖 Setup guide:")
        print("   1. Install following instructions in website: https://docs.github.com/en/copilot/how-tos/set-up/install-copilot-cli")
        print("   2. Authenticate: gh auth login")
        print("   3. Install Copilot: gh extension install github/gh-copilot")
    
    print("="*50)

if __name__ == "__main__":
    main()
