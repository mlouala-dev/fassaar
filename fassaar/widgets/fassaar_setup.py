"""First-run choices are also available later from the Lexicons menu."""
import shutil

from PyQt6.QtWidgets import (QComboBox, QFormLayout, QLabel, QLineEdit,
                              QWizard, QWizardPage)

from fassaar_engine import DEFAULT_INDEX


def page(wizard, title, description):
    panel = QWizardPage()
    panel.setTitle(title)
    panel.setSubTitle(description)
    wizard.addPage(panel)
    return QFormLayout(panel)


def message(form):
    label = QLabel()
    label.setWordWrap(True)
    form.addRow(label)
    return label


class Setup(QWizard):
    def __init__(self, options, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Set up Fassaar")
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        self.resize(640, 450)
        form = page(self, "Choose local indexes",
                    "Six dictionaries are included. Each level includes the indexes above it.")
        self.level = QComboBox()
        for key, name in (
            ("later", "Set up later"), ("search", "Dictionary and phrase search"),
            ("frequency", "Word frequency"), ("morphology", "Morphology"),
            ("semantic", "Semantic matching")):
            self.level.addItem(name, key)
        form.addRow("Build", self.level)
        self.device = QComboBox()
        self.device.addItem("CPU", "cpu")
        self.device.addItem("NVIDIA GPU (CUDA)", "cuda")
        form.addRow("BGE-M3 device", self.device)
        self.details = message(form)
        self.details.setMinimumHeight(5 * self.details.fontMetrics().lineSpacing())
        folder = next((p for p in DEFAULT_INDEX.parents if p.exists()), None)
        if folder:
            message(form).setText(f"Available disk space: {shutil.disk_usage(folder).free / 1e9:.1f} GB. "
                                  "Allow additional space for temporary files and models.")
        message(form).setText("You can return to Lexicons → Setup and indexes. "
                              "A custom dictionary keeps its own settings.")
        self.level.currentIndexChanged.connect(self.describe)
        self.level.setCurrentIndex(4 if options["semantic_mode"] == "auto" else 3)
        form = page(self, "Choose who screens definitions",
                    "This step filters the dictionary excerpts before translation. "
                    "Model calls are disabled in prompt previews.")
        self.route = QComboBox()
        for key, name in (("off", "Off"), ("ollama_local", "Ollama · local"),
                          ("ollama_cloud", "Ollama Cloud"), ("openai", "OpenAI API")):
            self.route.addItem(name, key)
        form.addRow("Screening", self.route)
        self.model = QLineEdit(options["screen_model"])
        form.addRow("Model", self.model)
        self.privacy = message(form)
        self.privacy.setMinimumHeight(3 * self.privacy.fontMetrics().lineSpacing())
        message(form).setText("Choose the translator separately under Translation → Options. "
                              "A remote translator receives the text and selected excerpts even "
                              "when screening is local. For offline use select local models for both steps.")
        self.route.currentIndexChanged.connect(self.describe)
        self.route.setCurrentIndex(max(0, self.route.findData(options["screen_provider"])))
        self.describe()

    def describe(self):
        level = self.level.currentData()
        self.device.setEnabled(level == "semantic")
        self.details.setText({
            "later": "No indexing now. The first lexical lookup builds the search index on demand.",
            "search": "About 440 MB. CPU only. Finds dictionary entries and quoted expressions.",
            "frequency": "About 580 MB. CPU only. Prioritises rare terms using aggregated book counts.",
            "morphology": "About 800 MB. CPU only. Adds analyses of inflected forms. "
                          "Allow several minutes for the initial build.",
            "semantic": "Several GB and a longer first run. Requires local BAAI/bge-m3 weights, "
                        "Python with PyTorch and Transformers, and nemotron-3.5-decision:8b in local Ollama. "
                        "Builds neighbours now and compares meanings on demand. No model downloads.",
        }[level])
        if not hasattr(self, 'privacy'):
            return
        route = self.route.currentData()
        self.model.setEnabled(route != "off")
        self.privacy.setText({
            "off": "Recommended for limited hardware or to avoid extra model requests.",
            "ollama_local": "Use a model that fits your RAM or GPU. Requires local Ollama on port 11434.",
            "ollama_cloud": "Sends text and definitions to Ollama Cloud. Requires OLLAMA_API_KEY. "
                            "Model requests consume quota.",
            "openai": "Sends text and definitions to OpenAI. Choose an OpenAI model and set "
                      "OPENAI_API_KEY. API charges may apply.",
        }[route])

    def selection(self):
        return (self.level.currentData(), self.device.currentData(),
                self.route.currentData(), self.model.text().strip() or "gemma4:31b")

    def validateCurrentPage(self):
        if self.currentId() == 1 and self.route.currentData() != "off":
            model = self.model.text().strip().lower()
            if not model or (self.route.currentData() == "ollama_local" and model.endswith((":cloud", "-cloud"))):
                self.privacy.setText("Enter a model for the selected provider. Local models cannot use cloud tags.")
                return False
            if self.route.currentData() == "openai" and model == "gemma4:31b":
                self.privacy.setText("Replace the Gemma tag with an OpenAI API model name.")
                return False
        return True
