# MarkConvert

MarkConvert is an advanced, high-performance web application designed to convert a wide variety of document and image formats into clean, structured Markdown. Powered by the open-source `markitdown` Python library, MarkConvert extends its base capabilities with powerful custom parsing—such as mathematical equation extraction, embedded image OCR, and vector graphic interpretation—making it perfectly optimized for AI and Large Language Model (LLM) prompting workflows.

## ✨ Core Features

### 📄 Comprehensive Document Conversion
- **Supported Formats**: PDF, Word (`.docx`), Excel (`.xlsx`), PowerPoint (`.pptx`), HTML, JSON, CSV, XML, and more.
- **REST API Endpoints**: 
  - `/convert`: Upload files via form-data for robust multi-format conversion.
  - `/convert-url`: Provide a URL to seamlessly extract and convert webpage content into Markdown.

### 🧮 Advanced Mathematical Equation Parsing
Unlike standard parsers, MarkConvert deeply inspects documents for mathematical formulas:
- **OMML to LaTeX Conversion**: Extracts Office Math Markup Language (OMML) directly from `.docx` and `.pptx` XML structures and cleanly translates it into LaTeX block formatting.
- **Unicode Math Normalization**: Automatically converts Unicode mathematical symbols, superscripts (²), and subscripts (ₙ) into properly delimited KaTeX/LaTeX syntax (`$...$` and `$$...$$`).
- **Vector Graphics Math Extraction**: Attempts to reconstruct mathematical formulas by rendering EMF/WMF graphics to Magick Vector Graphics (MVG) and applying heuristic line-and-fraction parsing to regenerate LaTeX.

### 🖼️ Embedded Image Processing & OCR
- **Smart Image Extraction**: Dynamically pulls embedded images from inside PDFs (using `pdfplumber`), DOCX, and XLSX files (via archive extraction).
- **Tesseract OCR Integration**: Uses `pytesseract` to scan raster images (PNG, JPG) and extract their text directly into the Markdown flow.
- **Memory-Safe Image Processing**: Implements intelligent downscaling (max 1500 pixels) and contrast enhancement via `Pillow` to prevent out-of-memory crashes on constrained servers like Heroku, while retaining high OCR accuracy.

### 🧹 Markdown Artifact Cleanup
MarkConvert post-processes the raw Markdown output to eliminate common document artifacts:
- Strips stray "Page X of Y" lines commonly leftover from PDFs.
- Removes orphaned PPTX slide numbers and date footer artifacts.
- Fixes spacing errors around bold (`**`) and italic (`__`) tags.
- Normalizes headers and bullet list spacing for pure, standard-compliant Markdown.

## 🚀 Local Development Setup

### 1. System Requirements
You will need Python 3.10+ and the Tesseract OCR engine installed on your system.
* **Ubuntu/Debian:**
  ```bash
  sudo apt-get update
  sudo apt-get install tesseract-ocr
  ```
* **macOS:**
  ```bash
  brew install tesseract
  ```

### 2. Application Setup
Clone the repository and set up your Python environment:
```bash
# Create and activate a virtual environment
python -m venv venv
source venv/bin/activate  # On Windows use: venv\Scripts\activate

# Install Python dependencies
pip install -r requirements.txt
```

### 3. Environment Variables
Copy the example environment file and configure your settings:
```bash
cp .env.example .env
```
*(Optionally modify `.env` to set your `SECRET_KEY` and `MAX_UPLOAD_MB` limits).*

### 4. Run the Application
```bash
python app.py
```
The application will be available at `http://localhost:5000`.

## ☁️ Heroku Deployment

MarkConvert is natively configured for Heroku, including memory limits, `Procfile` management, and Aptfile dependencies.

1. **Login to Heroku**:
   ```bash
   heroku login
   ```
2. **Create the App**:
   ```bash
   heroku create my-markconvert-app
   ```
3. **Add Buildpacks**:
   You must add the Apt buildpack to install Tesseract OCR alongside the standard Python buildpack.
   ```bash
   heroku buildpacks:add --index 1 heroku-community/apt
   heroku buildpacks:add --index 2 heroku/python
   ```
4. **Deploy**:
   ```bash
   git add .
   git commit -m "Deploy MarkConvert"
   git push heroku main
   ```
5. **Open Application**:
   ```bash
   heroku open
   ```

## 📝 License

This project is licensed under the MIT License.
