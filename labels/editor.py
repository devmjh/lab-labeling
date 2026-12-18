"""Single-window editor. A print action freezes the exact previewed batch."""

from dataclasses import asdict
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QThread, Signal, QSettings, QSignalBlocker
from PySide6.QtGui import QImage, QPixmap, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFormLayout,
    QPlainTextEdit,
    QLineEdit,
    QComboBox,
    QSpinBox,
    QDoubleSpinBox,
    QCheckBox,
    QTabWidget,
    QFileDialog,
    QMessageBox,
    QScrollArea,
    QSplitter,
)
from deluxe_label import Media, Design, prepare, save, load, records, export, dispatch


class Sender(QThread):
    result = Signal(str)

    def run(self):
        try:
            message = dispatch(*self.job)
        except Exception as exc:
            message = str(exc)
        self.result.emit(message)


class Window(QWidget):
    def __init__(self, m, d, args, rows, calibration_path=None):
        super().__init__()
        if calibration_path is None:
            calibration_path = Path(__file__).resolve().parents[1] / "local" / "studio.ini"
        self.calibration = QSettings(str(calibration_path), QSettings.IniFormat)
        self.setWindowTitle("Lab Labels  /  Studio")
        self.resize(1050, 730)
        self.rows = rows
        self.batch = []
        self.fields = {}
        self.timer = QTimer(self, singleShot=True, interval=180)
        self.timer.timeout.connect(self.preview)
        self.sender = Sender(self)
        self.sender.result.connect(self.outcome)
        self.sender.finished.connect(self.refresh)
        self.setStyleSheet("""
        QWidget {font: 14px 'Segoe UI'; color:#193248; background:#f4f7fa}
        QLabel#title {font-size:23px;font-weight:700}
        QLineEdit,QPlainTextEdit,QSpinBox,QDoubleSpinBox,QComboBox,QPushButton {
          border:1px solid #bdccd7; border-radius:5px; padding:6px; background:white}
        QPushButton:hover {background:#e0edf6}
        QPushButton#send {background:#046b60;color:white;font-weight:700;padding:12px}
        QPushButton:disabled,QPushButton#send:disabled {background:#dae1e6;color:#6b7e8b}
        QTabBar::tab {padding:9px} QTabBar::tab:selected {background:white;color:#006960}
        QTabWidget::pane,QScrollArea {border:0}
        QLabel#canvas {background:#dce6ed;border-radius:10px}
        QLabel#warning {color:#a34111;font-weight:bold}
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)

        def bar(parent):
            row = QHBoxLayout()
            parent.addLayout(row)
            return row

        def button(parent, title, action):
            b = QPushButton(title)
            b.clicked.connect(action)
            parent.addWidget(b)
            return b

        head = bar(root)
        head.addWidget(QLabel("Lab Labels", objectName="title"))
        head.addStretch()
        button(head, "Open template", lambda: self.template(False))
        button(head, "Save template", lambda: self.template(True))
        button(head, "CSV / Excel", self.batch_file)
        button(head, "Clear batch", lambda: self.set_rows([{}]))
        split = QSplitter()
        root.addWidget(split, 1)
        left, right = QWidget(), QWidget()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([410, 590])
        editor, proof = QVBoxLayout(left), QVBoxLayout(right)
        labelbar = bar(editor)
        labelbar.addWidget(QLabel("Label text"))
        labelbar.addStretch()
        button(
            labelbar,
            "One word per line",
            lambda: self.text.setPlainText("\n".join(self.text.toPlainText().split())),
        )
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Type a label here. Press Enter for another line.")
        self.text.textChanged.connect(self.changed)
        self.text.setMaximumHeight(145)
        editor.addWidget(self.text)
        self.columns = QLabel()
        self.columns.setWordWrap(True)
        self.columns.setTextFormat(Qt.PlainText)
        editor.addWidget(self.columns)
        tabs = QTabWidget()
        editor.addWidget(tabs, 1)

        def page(name):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            widget = QWidget()
            scroll.setWidget(widget)
            tabs.addTab(scroll, name)
            form = QFormLayout(widget)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            return form

        def field(key, title, values=None, picker=None):
            if isinstance(values, dict):
                obj = QComboBox()
                for value, label in values.items():
                    obj.addItem(label, value)
                obj.currentIndexChanged.connect(self.changed)
            elif isinstance(values, tuple):
                obj = QSpinBox()
                obj.setRange(*values)
                obj.valueChanged.connect(self.changed)
            elif values == "bool":
                obj = QCheckBox()
                obj.toggled.connect(self.changed)
            else:
                obj = QLineEdit()
                obj.textChanged.connect(self.changed)
            self.fields[key] = obj
            if picker:
                h = QHBoxLayout()
                h.addWidget(obj)
                button(h, "Browse", lambda: self.pick(obj, picker))
                form.addRow(title, h)
            else:
                form.addRow(title, obj)
            return obj

        form = page("Type")
        field(
            "mode",
            "Sizing",
            dict(
                best="Best Fit · each line",
                uniform="Uniform lines",
                header="Large header",
                wrap="Wrap and shrink",
                custom="Custom point size",
            ),
        )
        field("align", "Align", dict(center="Center", left="Left", right="Right"))
        fonts = "Fonts (*.ttf *.otf)"
        field("font", "Body font", picker=fonts).setPlaceholderText("Bitstream Vera")
        field("header_font", "Header font", picker=fonts).setPlaceholderText(
            "Vera Bold"
        )
        field("header", "Header height %", (10, 90))
        field("points", "Custom pt", (1, 144))
        field("minimum", "Minimum auto pt", (1, 144))
        form = page("Graphics")
        field("border", "Border", dict(none="None", rounded="Rounded", square="Square"))
        field("icon", "Icon", picker="Artwork (*.png *.svg)").setPlaceholderText(
            "Type cake or browse"
        )
        field("dither", "Dither", "bool")
        field(
            "code",
            "Barcode",
            {
                "none": "None",
                "qr": "QR",
                "matrix": "Data Matrix",
                "128": "Code 128",
                "native128": "Code 128 · native ZPL",
            },
        )
        field("data", "Code value")
        form = page("Stock")
        self.size = QLineEdit()
        self.size.textChanged.connect(self.changed)
        self.size.setPlaceholderText("2x1 or 57x32mm")
        sizes = QHBoxLayout()
        sizes.addWidget(self.size)
        button(sizes, "Apply", self.dimensions)
        form.addRow("Custom size", sizes)
        stock = QHBoxLayout()
        button(stock, "Lab 57 × 32", lambda: self.populate(Media()))
        button(stock, "Load profile", lambda: self.template(False, True))
        button(stock, "Save profile", lambda: self.template(True, True))
        form.addRow(stock)
        field("dpi", "Resolution", {203: "203 dpi", 300: "300 dpi"})
        field("width", "Width · dots", (32, 1248))
        field("height", "Height · dots", (32, 4000))
        field("margin", "Margin · dots", (0, 500))
        field("top", "Label top · dots", (-120, 120))
        field("rotation", "Rotate", {i: f"{i}°" for i in (0, 90, 180, 270)})
        field(
            "sensing",
            "Sensor",
            dict(gap="Gap / web", mark="Black mark", continuous="Continuous"),
        )
        field("darkness", "Darkness", (-1, 30)).setSpecialValueText("Printer default")
        field("speed", "Speed · in/s", (0, 6)).setSpecialValueText("Printer default")
        form = page("Printer")
        self.host = QLineEdit(args.ip)
        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(0.1, 60)
        self.timeout.setValue(args.timeout)
        form.addRow("Host · 9100", self.host)
        form.addRow("Timeout · sec", self.timeout)
        form.addRow(
            QLabel(
                "Check stock and resolution before sending.\nCustom settings may change printer defaults."
            )
        )
        self.info = QLabel()
        proof.addWidget(self.info)
        self.canvas = QLabel(objectName="canvas", alignment=Qt.AlignCenter)
        self.canvas.setMinimumSize(260, 200)
        self.canvas.setSizePolicy(
            self.canvas.sizePolicy().Policy.Ignored,
            self.canvas.sizePolicy().Policy.Ignored,
        )
        self.viewport = QScrollArea()
        self.viewport.setWidgetResizable(True)
        self.viewport.setWidget(self.canvas)
        proof.addWidget(self.viewport, 1)
        split.splitterMoved.connect(lambda *_: self.show_row())
        controls = bar(proof)
        controls.addWidget(QLabel("Preview row"))
        self.row = QSpinBox()
        self.row.valueChanged.connect(self.show_row)
        controls.addWidget(self.row)
        self.actual = QCheckBox("1:1 dots")
        self.actual.toggled.connect(self.show_row)
        controls.addWidget(self.actual)
        controls.addStretch()
        controls.addWidget(QLabel("Copies per row"))
        self.copies = QSpinBox()
        self.copies.setRange(1, 999)
        self.copies.setValue(args.copies)
        self.copies.valueChanged.connect(self.changed)
        controls.addWidget(self.copies)
        self.warning = QLabel(objectName="warning")
        self.status = QLabel(
            "Dry run · export only" if args.dry_run else "Ready for review"
        )
        for label in (self.warning, self.status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            proof.addWidget(label)
        footer = bar(proof)
        self.output = button(footer, "Export PNG + ZPL", self.write)
        self.send = button(footer, "Print   Ctrl + Enter", self.print_job)
        self.send.setObjectName("send")
        self.dry = args.dry_run
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(key), self, activated=self.print_job)
        self.populate(m, d, use_calibration=getattr(args, "top", None) is None)
        self.fields["top"].valueChanged.connect(self.remember_lab_top)
        self.set_rows(rows)
        self.preview()

    def changed(self, *_):
        self.batch = []
        if hasattr(self, "send"):
            self.refresh()
            self.canvas.clear()
            self.timer.start()

    def refresh(self):
        self.output.setEnabled(bool(self.batch))
        self.send.setEnabled(
            bool(self.batch) and not self.dry and not self.sender.isRunning()
        )

    def set_rows(self, rows):
        self.batch = []
        self.rows = rows
        self.row.setRange(1, len(rows))
        self.columns.setText(
            "  ".join(
                ["{DATE}", "{TIME}", "{SEQ:001}"] + ["{" + key + "}" for key in rows[0]]
            )
        )
        self.changed()

    def remember_lab_top(self, value):
        media, _ = self.settings()
        if media.is_lab_stock:
            self.calibration.setValue("lab_stock/top", value)
            self.calibration.sync()
            if self.calibration.status() != QSettings.NoError:
                QMessageBox.warning(self, "Calibration", "Could not save the stock calibration.")

    def populate(self, m, d=None, use_calibration=True):
        self.size.clear()
        values = asdict(m)
        if use_calibration and m.is_lab_stock and m.top == Media().top:
            values["top"] = self.calibration.value("lab_stock/top", m.top, type=int)
        if d:
            values.update(asdict(d))
            self.text.setPlainText(values.pop("text"))
        for k, v in values.items():
            field = self.fields[k]
            if isinstance(field, QComboBox):
                index = field.findData(v)
                if index < 0:
                    raise ValueError(f"Unknown {k}")
                field.setCurrentIndex(index)
            elif k == "top":
                with QSignalBlocker(field):
                    field.setValue(v)
            elif isinstance(field, QSpinBox):
                field.setValue(field.minimum() if v is None else v)
            elif isinstance(field, QCheckBox):
                field.setChecked(v)
            else:
                field.setText(v)
        self.changed()

    def settings(self):
        values = {"text": self.text.toPlainText()}
        for k, obj in self.fields.items():
            if isinstance(obj, QComboBox):
                v = obj.currentData()
            elif isinstance(obj, QSpinBox):
                v = obj.value()
            elif isinstance(obj, QCheckBox):
                v = obj.isChecked()
            else:
                v = obj.text().strip()
            values[k] = v
        if values["darkness"] == -1:
            values["darkness"] = None
        if not values["speed"]:
            values["speed"] = None
        return Media(**{k: values.pop(k) for k in asdict(Media())}), Design(**values)

    def dimensions(self):
        try:
            m = Media.measured(
                self.size.text().strip().lower(), self.fields["dpi"].currentData()
            )
            m.check()
            for k in ("width", "height"):
                self.fields[k].setValue(getattr(m, k))
            with QSignalBlocker(self.fields["top"]):
                self.fields["top"].setValue(m.top)
            self.size.clear()
        except Exception as exc:
            QMessageBox.warning(self, "Check size", str(exc))

    def pick(self, obj, filters):
        path, _ = QFileDialog.getOpenFileName(self, "Choose file", "", filters)
        if path:
            obj.setText(path)

    def template(self, writing, stock=False):
        dialog = QFileDialog.getSaveFileName if writing else QFileDialog.getOpenFileName
        path, _ = dialog(self, "Stock" if stock else "Template", "", "JSON (*.json)")
        if not path:
            return
        try:
            if writing:
                m, d = self.settings()
                save(path, m, Design() if stock else d)
            else:
                m, d = load(path)
                self.populate(m, None if stock else d)
        except Exception as exc:
            QMessageBox.warning(self, "Template error", str(exc))

    def batch_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose batch", "", "Data (*.csv *.xlsx)"
        )
        if path:
            try:
                self.set_rows(records(path))
            except Exception as exc:
                QMessageBox.warning(self, "Batch error", str(exc))

    def preview(self):
        mode = self.fields["mode"].currentData()
        for k in ("header", "header_font"):
            self.fields[k].setEnabled(mode == "header")
        self.fields["points"].setEnabled(mode == "custom")
        self.fields["minimum"].setEnabled(mode != "custom")
        self.timer.stop()
        self.batch = []
        self.canvas.clear()
        self.info.setText("Preview")
        try:
            if self.size.text().strip():
                raise ValueError("Press Apply to use the new stock size.")
            m, d = self.settings()
            self.batch = prepare(m, d, self.rows, self.copies.value())
            total = len(self.batch) * self.copies.value()
            self.info.setText(
                f"{m.width} × {m.height} dots    /    {m.dpi} dpi    /    {total} label{'s' if total!=1 else ''}"
            )
            self.show_row()
        except Exception as exc:
            self.warning.setText(str(exc))
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.batch:
            QTimer.singleShot(0, self.show_row)

    def show_row(self, *_):
        if not self.batch or self.row.value() > len(self.batch):
            return
        proof = self.batch[self.row.value() - 1][0]
        self.warning.setText(proof.warning)
        im = proof.image.convert("L")
        q = QImage(
            im.tobytes(), im.width, im.height, im.width, QImage.Format_Grayscale8
        ).copy()
        pix = QPixmap.fromImage(q)
        if self.actual.isChecked():
            pix.setDevicePixelRatio(self.devicePixelRatioF())
            self.canvas.setMinimumSize(pix.deviceIndependentSize().toSize())
        else:
            self.canvas.setMinimumSize(260, 200)
            pix = pix.scaled(
                max(1, self.viewport.width() - 28),
                max(1, self.viewport.height() - 28),
                Qt.KeepAspectRatio,
                Qt.FastTransformation,
            )
        self.canvas.setPixmap(pix)

    def write(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export label", "label.zpl", "ZPL (*.zpl)"
        )
        if path:
            try:
                export(self.batch, path)
                self.status.setText("Saved preview and ZPL · " + path)
            except Exception as exc:
                QMessageBox.warning(self, "Export error", str(exc))

    def print_job(self):
        if not self.send.isEnabled():
            return
        total = len(self.batch) * self.copies.value()
        host = self.host.text().strip()
        if (
            QMessageBox.question(
                self, "Check preview", f"Send {total} label(s) to {host} on port 9100?"
            )
            != QMessageBox.Yes
        ):
            return
        self.send.setEnabled(False)
        self.status.setText("Checking printer…")
        self.sender.job = ([job for _, job in self.batch], host, self.timeout.value())
        self.sender.start()

    def outcome(self, message):
        self.status.setText(message)

    def closeEvent(self, event):
        if self.sender.isRunning():
            event.ignore()
        else:
            event.accept()


def launch(m, d, args, rows):
    app = QApplication([])
    app.setStyle("Fusion")
    window = Window(m, d, args, rows)
    window.show()
    app.exec()
