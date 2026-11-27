#!/usr/bin/env python3
"""
Simple test script to verify the app works locally before deploying
"""

import os
import sys

def check_file_exists(filepath, description):
    """Check if a required file exists."""
    if os.path.exists(filepath):
        print(f"✓ {description}")
        return True
    else:
        print(f"✗ {description} - MISSING: {filepath}")
        return False

def check_env_file():
    """Check if .env file exists and has required variables."""
    if not os.path.exists('.env'):
        print("⚠ .env file not found (optional for local testing)")
        print("  Create from: cp .env.example .env")
        return False

    with open('.env', 'r') as f:
        content = f.read()
        has_token = 'GITHUB_TOKEN=' in content and 'your_github_token_here' not in content
        has_repo = 'GITHUB_REPO=' in content and 'your_org/your_repo' not in content

        if has_token and has_repo:
            print("✓ .env file configured")
            return True
        else:
            print("⚠ .env file exists but needs configuration")
            print("  Set GITHUB_TOKEN and GITHUB_REPO")
            return False

def check_dependencies():
    """Check if Python dependencies are installed."""
    try:
        import flask
        import gpxpy
        import geopy
        import requests
        print("✓ Python dependencies installed")
        return True
    except ImportError as e:
        print(f"✗ Missing Python dependency: {e}")
        print("  Run: pip install -r requirements.txt")
        return False

def main():
    print("Berlin Running Club - Route Namer Web App")
    print("Local Environment Check")
    print("=" * 50)
    print()

    all_ok = True

    # Check required files
    print("Checking required files...")
    all_ok &= check_file_exists('app.py', 'Flask application')
    all_ok &= check_file_exists('route_utils.py', 'Route processing logic')
    all_ok &= check_file_exists('templates/index.html', 'Web interface')
    all_ok &= check_file_exists('requirements.txt', 'Dependencies list')
    all_ok &= check_file_exists('Dockerfile', 'Container config')
    print()

    # Check dependencies
    print("Checking Python dependencies...")
    deps_ok = check_dependencies()
    print()

    # Check environment configuration
    print("Checking environment configuration...")
    env_ok = check_env_file()
    print()

    # Summary
    print("=" * 50)
    if all_ok and deps_ok:
        print("✓ All required files present")
        print("✓ All dependencies installed")

        if env_ok:
            print("✓ Environment configured")
            print()
            print("Ready to run!")
            print()
            print("Start the app with:")
            print("  python app.py")
            print()
            print("Then visit: http://localhost:8080")
        else:
            print()
            print("Almost ready!")
            print()
            print("To enable GitHub integration:")
            print("  1. cp .env.example .env")
            print("  2. Edit .env with your GitHub token and repo")
            print()
            print("You can still test locally without GitHub:")
            print("  python app.py")
            print()
            print("Note: 'Save to GitHub' button won't work without .env")
    else:
        print("✗ Some checks failed")
        print()
        print("Fix the issues above and run this script again")
        sys.exit(1)

if __name__ == '__main__':
    main()
