import subprocess
import tempfile
import os
import shutil
import logging

def run_copilot_isolated(prompt: str, model: str = "gpt-5", timeout: int = 60) -> str:
    """
    Run copilot CLI using the WORKING approach from copilot_summarizer.py.
    Uses direct subprocess call without PowerShell complications.
    """
    logger = logging.getLogger(__name__)
    
    try:
        print(f'🚀 Calling Copilot CLI with prompt length: {len(prompt)} chars')
        print(f'📝 Prompt preview: {prompt[:200]}...')
        
        # Direct call to copilot CLI - THIS IS WHAT WORKS!
        # No PowerShell, no temp files, no array splatting - just direct subprocess
        # On Windows, use copilot.cmd to ensure it's found
        copilot_cmd = 'copilot.cmd' if os.name == 'nt' else 'copilot'
        
        result = subprocess.run(
            [copilot_cmd, '-p', prompt, '--model', model],
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=timeout,
            shell=False  # No shell needed when copilot is in PATH
        )
        
        print(f"✅ Copilot CLI completed with return code: {result.returncode}")
        
        if result.returncode == 0 and result.stdout:
            response = result.stdout.strip()
            print(f"📝 Response length: {len(response)} chars")
            return response
        else:
            error_msg = result.stderr.strip() if result.stderr else 'Unknown error'
            logger.warning(f"❌ Copilot CLI failed (code {result.returncode}): {error_msg}")
            return f"Error: {error_msg}"
            
    except subprocess.TimeoutExpired:
        logger.error(f"❌ Copilot request timed out after {timeout} seconds")
        return f"Error: Timeout after {timeout}s"
    except FileNotFoundError:
        logger.error("❌ Copilot executable not found in PATH")
        return "Error: Copilot CLI not found"
    except Exception as e:
        logger.error(f"❌ Exception during Copilot CLI execution: {str(e)}")
        return f"Exception: {str(e)}"



# Use DIRECT prompt style that works in JIRA summarizer - no "You are..." preamble
prompt_text = "Summarize these documents for the query about EMV compliance. Document 1: To be up to date and compliant with NBS, major card brands, and now major fleet card brands for EMV transactions so that our customers can use EPS to process transactions securely and avoid liability shift fines. Document 2: Ensuring compliance with Worldpay and major card brands for EMV transactions to avoid liability shift fines."

summary = run_copilot_isolated(prompt_text)
print(summary)