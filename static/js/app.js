document.addEventListener('DOMContentLoaded', () => {
  const dropZone = document.getElementById('drop-zone');
  const fileInput = document.getElementById('file-input');
  const browseBtn = document.getElementById('browse-btn');
  const urlInput = document.getElementById('url-input');
  const convertBtn = document.getElementById('convert-btn');

  // Drag and drop setup
  if (dropZone) {
    ['dragenter', 'dragover', 'dragleave', 'drop'].forEach(eventName => {
      dropZone.addEventListener(eventName, preventDefaults, false);
    });

    ['dragenter', 'dragover'].forEach(eventName => {
      dropZone.addEventListener(eventName, () => {
        dropZone.classList.add('dragover');
      }, false);
    });

    ['dragleave', 'drop'].forEach(eventName => {
      dropZone.addEventListener(eventName, () => {
        dropZone.classList.remove('dragover');
      }, false);
    });

    dropZone.addEventListener('drop', (e) => {
      const dt = e.dataTransfer;
      const files = dt.files;
      if (files && files.length > 0) {
        handleFile(files[0]);
      }
    }, false);

    browseBtn.addEventListener('click', () => {
      fileInput.click();
    });

    fileInput.addEventListener('change', (e) => {
      if (e.target.files && e.target.files.length > 0) {
        handleFile(e.target.files[0]);
      }
    });

    convertBtn.addEventListener('click', () => {
      const url = urlInput.value.trim();
      if (url) {
        handleUrl(url);
      } else {
        showToast('Please enter a valid URL', true);
      }
    });

    urlInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        const url = urlInput.value.trim();
        if (url) {
          handleUrl(url);
        } else {
          showToast('Please enter a valid URL', true);
        }
      }
    });
  }

  // Result page setup
  if (window.location.pathname === '/result') {
    loadResult();
    setupResultInteractions();
  }
});

function preventDefaults(e) {
  e.preventDefault();
  e.stopPropagation();
}

function showToast(message, isError = false) {
  let toast = document.getElementById('toast');
  if (!toast) {
    toast = document.createElement('div');
    toast.id = 'toast';
    toast.className = 'toast';
    document.body.appendChild(toast);
  }
  
  toast.className = `toast show ${isError ? 'error' : ''}`;
  
  const icon = isError ? 'alert-circle' : 'check-circle-2';
  toast.innerHTML = `
    <i data-lucide="${icon}" style="color: ${isError ? 'var(--error)' : 'var(--success)'}; width: 18px; height: 18px;"></i>
    <span style="font-weight: 500">${message}</span>
  `;
  if (window.lucide) lucide.createIcons({root: toast});

  setTimeout(() => {
    toast.classList.remove('show');
  }, 3000);
}

function setLoading(isLoading) {
  const dropZone = document.getElementById('drop-zone');
  if (!dropZone) return;
  if (isLoading) {
    dropZone.dataset.originalHtml = dropZone.innerHTML;
    dropZone.style.pointerEvents = 'none';
    dropZone.innerHTML = `
      <div style="display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100%;">
        <div class="loader" style="margin-bottom: 1rem;"></div>
        <h3 class="headline" style="font-size: 1.5rem; margin-bottom: 0.5rem;">Converting...</h3>
        <p style="color: var(--body-muted)">Please wait while we process your document.</p>
      </div>
    `;
  } else {
    dropZone.style.pointerEvents = '';
    if (dropZone.dataset.originalHtml) {
      dropZone.innerHTML = dropZone.dataset.originalHtml;
      rebindBrowseButton();
    }
  }
}

function rebindBrowseButton() {
  const browseBtn = document.getElementById('browse-btn');
  const fileInput = document.getElementById('file-input');
  if (browseBtn && fileInput) {
    browseBtn.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', (e) => {
      if (e.target.files && e.target.files.length > 0) handleFile(e.target.files[0]);
    });
  }
}

async function handleFile(file) {
  if (file.size > 16 * 1024 * 1024) {
    showToast('File size exceeds 16MB limit', true);
    return;
  }

  setLoading(true);
  const formData = new FormData();
  formData.append('file', file);

  try {
    const res = await fetch('/convert', {
      method: 'POST',
      body: formData
    });
    
    const data = await res.json();
    if (!res.ok || !data.success) {
      throw new Error(data.error || 'Conversion failed');
    }

    sessionStorage.setItem('markconvert_result', JSON.stringify(data));
    window.location.href = '/result';
  } catch (err) {
    setLoading(false);
    showToast(err.message, true);
  }
}

async function handleUrl(url) {
  setLoading(true);

  try {
    const res = await fetch('/convert-url', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({ url })
    });
    
    const data = await res.json();
    if (!res.ok || !data.success) {
      throw new Error(data.error || 'Conversion failed');
    }

    sessionStorage.setItem('markconvert_result', JSON.stringify(data));
    window.location.href = '/result';
  } catch (err) {
    setLoading(false);
    showToast(err.message, true);
  }
}

function loadResult() {
  const resultStr = sessionStorage.getItem('markconvert_result');
  if (!resultStr) {
    window.location.href = '/';
    return;
  }

  try {
    const result = JSON.parse(resultStr);
    
    // Set UI elements
    document.getElementById('filename-display').textContent = result.filename;
    document.getElementById('filesize-display').textContent = result.size_mb > 0 ? `${result.size_mb} MB` : 'URL';
    document.getElementById('linecount-display').textContent = `${result.lines} Lines`;
    const charCountEl = document.getElementById('charcount-display');
    if (charCountEl) charCountEl.textContent = `${result.chars} Chars`;
    
    // Update nav breadcrumb
    const navFilename = document.getElementById('filename-display-nav');
    if (navFilename) navFilename.innerHTML = `<i data-lucide="arrow-left" style="width: 18px; height: 18px;"></i> Home`;
    
    // Set Raw Markdown
    const mdCode = document.getElementById('markdown-code');
    mdCode.textContent = result.markdown;
    
    // Render Markdown to HTML for the Rendered Preview Pane
    const renderedHtmlPane = document.getElementById('rendered-html-content');
    if (renderedHtmlPane && window.marked) {
      renderedHtmlPane.innerHTML = marked.parse(result.markdown);
      
      // Render LaTeX math expressions with KaTeX
      if (window.renderMathInElement) {
        renderMathInElement(renderedHtmlPane, {
          delimiters: [
            {left: '$$', right: '$$', display: true},
            {left: '$', right: '$', display: false},
            {left: '\\(', right: '\\)', display: false},
            {left: '\\[', right: '\\]', display: true}
          ],
          throwOnError: false,
          errorColor: '#cc0000'
        });
      }
    }
    
    // Render code highlighting if available
    if (window.hljs) {
      hljs.highlightElement(mdCode);
    }
    
    showToast('Conversion complete!');
  } catch (e) {
    console.error(e);
    showToast('Failed to load results', true);
  }
}

function setupResultInteractions() {
  const copyBtn = document.getElementById('copyBtn');
  const downloadBtn = document.getElementById('downloadBtn');

  copyBtn?.addEventListener('click', async () => {
    const text = document.getElementById('markdown-code').textContent;
    try {
      await navigator.clipboard.writeText(text);
      const originalHtml = copyBtn.innerHTML;
      copyBtn.innerHTML = '<i data-lucide="check" style="color: var(--success); width: 16px; height: 16px;"></i> <span style="color: var(--success)">Copied!</span>';
      if (window.lucide) lucide.createIcons({root: copyBtn});
      setTimeout(() => {
        copyBtn.innerHTML = originalHtml;
        if (window.lucide) lucide.createIcons({root: copyBtn});
      }, 2000);
    } catch (err) {
      showToast('Failed to copy', true);
    }
  });

  downloadBtn?.addEventListener('click', () => {
    const text = document.getElementById('markdown-code').textContent;
    const filename = document.getElementById('filename-display').textContent || 'document.md';
    const blob = new Blob([text], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    
    // Add .md extension if not present
    let outName = filename;
    if (outName.includes('.')) {
      outName = outName.substring(0, outName.lastIndexOf('.'));
    }
    a.download = `${outName}.md`;
    
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  });
}
