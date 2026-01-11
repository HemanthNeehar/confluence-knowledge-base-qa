#!/usr/bin/env python3
"""
Post-installation setup script for Confluence Knowledge Base QA
Creates .env file from template if it doesn't exist
"""
import os
import sys
from pathlib import Path

def create_env_file():
    """Create .env file from template if it doesn't exist."""
    project_root = Path(__file__).parent
    env_file = project_root / ".env"
    env_example = project_root / ".env.example"
    
    # If .env already exists, don't overwrite
    if env_file.exists():
        print("✅ .env file already exists - skipping creation")
        return True
    
    # Template content
    env_template = """# Confluence Configuration
ATLASSIAN_URL=https://your-domain.atlassian.net/wiki
ATLASSIAN_USERNAME=your-email@company.com
ATLASSIAN_API_TOKEN=your-api-token-here

# Application Configuration
APP_HOST=localhost
APP_PORT=8000
MAX_DOCUMENTS=10

# GitHub Copilot CLI Configuration
USE_COPILOT_CLI=true
COPILOT_TIMEOUT=120

# Note: Ensure your ATLASSIAN_URL includes /wiki suffix for proper API routing
"""
    
    try:
        # Create .env file
        with open(env_file, 'w') as f:
            f.write(env_template)
        
        # Also create .env.example if it doesn't exist
        if not env_example.exists():
            with open(env_example, 'w') as f:
                f.write(env_template)
        
        print("✅ Created .env file with template configuration")
        print("⚠️  IMPORTANT: Please edit .env file with your actual credentials:")
        print(f"   - Edit: {env_file}")
        print("   - Set ATLASSIAN_URL (include /wiki suffix)")
        print("   - Set ATLASSIAN_USERNAME (your email)")
        print("   - Set ATLASSIAN_API_TOKEN (generate from Atlassian)")
        return True
        
    except Exception as e:
        print(f"❌ Error creating .env file: {e}", file=sys.stderr)
        return False

def verify_github_copilot():
    """Verify GitHub Copilot CLI is installed and accessible."""
    import subprocess
    
    print("\n🔍 Verifying GitHub Copilot CLI installation...")
    
    # Try multiple possible Copilot CLI commands
    copilot_commands = [
        ['copilot', '--version'],
        ['copilot.cmd', '--version'],
        ['gh', 'copilot', '--version']
    ]
    try:
        for cmd in copilot_commands:
            try:
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    shell=False
                )
                if result.returncode == 0:
                    version = result.stdout.strip() if result.stdout else "version unknown"
                    print(f"✅ GitHub Copilot CLI found: {version} (command: {' '.join(cmd)})")
                    return True
                # If command found but error, continue to next
            except FileNotFoundError:
                continue

            print("❌ GitHub Copilot CLI not found")
            print("\n📋 Installation instructions:")
            print("   1. Install GitHub CLI: https://cli.github.com/")
            print("   2. Install Copilot extension: gh extension install github/gh-copilot")
            print("   3. Authenticate: gh auth login")
            print("   4. Verify: gh copilot --version")
            return False
    except Exception as e:
        print(f"⚠️  Could not verify GitHub Copilot CLI: {e}")
        return False

def main():
    """Main setup function."""
    print("=" * 70)
    print("🚀 Confluence Knowledge Base QA - Post-Installation Setup")
    print("=" * 70)
    
    success = True
    
    # Step 1: Create .env file
    print("\n📝 Step 1: Environment Configuration")
    if not create_env_file():
        success = False
    
    # Step 2: Verify GitHub Copilot CLI
    print("\n🔧 Step 2: Verifying Dependencies")
    copilot_available = verify_github_copilot()
    
    # Final status
    print("\n" + "=" * 70)
    if success and copilot_available:
        print("✅ Setup completed successfully!")
        print("\n📋 Next steps:")
        print("   1. Edit .env file with your Atlassian credentials")
        print("   2. Ensure GitHub Copilot CLI is authenticated: gh auth login")
        print("   3. Start the backend: python -m uvicorn src.api.main:app --port 8000")
        print("   4. Start the frontend: streamlit run src/frontend/app.py --server.port 8502")
    elif success:
        print("⚠️  Setup completed with warnings")
        print("   - .env file created successfully")
        print("   - GitHub Copilot CLI not found or not configured")
        print("\n📋 Action required:")
        print("   1. Install and configure GitHub Copilot CLI (see above)")
        print("   2. Edit .env file with your Atlassian credentials")
    else:
        print("❌ Setup encountered errors")
        print("   Please resolve the issues above and try again")
    
    print("=" * 70)
    
    return 0 if (success and copilot_available) else 1

if __name__ == "__main__":
    sys.exit(main())
