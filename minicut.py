"""MiniCut - trình chỉnh sửa video đơn giản (giống CapCut bản nhỏ).
Cần: Python 3.10+, FFmpeg (có trong PATH), và: pip install PySide6
Chạy: python minicut.py
"""
import sys, os, subprocess, tempfile, shutil, itertools
from PySide6.QtCore import Qt, QUrl, QSize
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QPushButton, QLabel, QSlider, QDoubleSpinBox, QLineEdit,
    QFileDialog, QMessageBox, QProgressDialog, QAbstractItemView, QListView, QFormLayout)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget

W, H = 1280, 720
FONT = "C\\:/Windows/Fonts/arial.ttf"  # hỗ trợ tiếng Việt
STYLE = """
QMainWindow,QWidget{background:#1b1b1f;color:#eee;font-size:13px}
QPushButton{background:#2d2d34;border:1px solid #3a3a44;padding:6px 10px;border-radius:5px}
QPushButton:hover{background:#3a3a44}
QListWidget{background:#24242a;border:1px solid #33333b}
QListWidget::item{background:#33333b;border-radius:4px;margin:2px}
QListWidget::item:selected{background:#00c2a8;color:#000}
QLineEdit,QDoubleSpinBox{background:#24242a;border:1px solid #3a3a44;padding:4px}
"""


# Tìm ffmpeg/ffprobe nằm cạnh app (khi đóng gói .exe) trước, rồi mới tới PATH
BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
os.environ["PATH"] = BASE + os.pathsep + os.environ.get("PATH", "")


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=0x08000000 if os.name == "nt" else 0)  # ẩn cửa sổ đen
    if r.returncode:
        raise RuntimeError(r.stderr[-800:])
    return r.stdout


def probe(path):
    try:
        d = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                       "-of", "csv=p=0", path]).strip())
        a = bool(run(["ffprobe", "-v", "error", "-select_streams", "a",
                      "-show_entries", "stream=codec_type", "-of", "csv=p=0", path]).strip())
        return d, a
    except Exception:
        return None, False


def label(c):
    t = (c["end"] - c["start"]) / c["speed"]
    return f"{c['name'][:14]}\n{t:.1f}s" + ("  [T]" if c["text"].strip() else "")


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MiniCut - Trình chỉnh sửa video")
        self.resize(1300, 820)
        self.clips, self.ids, self.cur, self.music = {}, itertools.count(1), None, None
        self.pending_seek = None

        # --- Xem trước ---
        self.video = QVideoWidget()
        self.video.setStyleSheet("background:black")
        self.player, self.audio = QMediaPlayer(), QAudioOutput()
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.play_btn = QPushButton("▶ Phát / Dừng")
        self.seek = QSlider(Qt.Horizontal)
        self.play_btn.clicked.connect(self.toggle_play)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.player.durationChanged.connect(lambda d: self.seek.setRange(0, d))
        self.player.positionChanged.connect(self.on_pos)
        self.player.mediaStatusChanged.connect(self.on_status)

        # --- Thư viện ---
        self.bin = QListWidget()
        self.bin.itemDoubleClicked.connect(lambda _: self.add_to_timeline())
        b_imp, b_add = QPushButton("＋ Nhập video"), QPushButton("Thêm vào timeline ↓")
        b_imp.clicked.connect(self.import_media)
        b_add.clicked.connect(self.add_to_timeline)

        # --- Thuộc tính clip ---
        self.sp_start, self.sp_end, self.sp_speed = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for s in (self.sp_start, self.sp_end):
            s.setDecimals(2); s.setSingleStep(0.1); s.setMaximum(99999); s.setSuffix(" s")
        self.sp_speed.setRange(0.5, 2.0); self.sp_speed.setSingleStep(0.25); self.sp_speed.setValue(1.0)
        self.sp_speed.setSuffix("x")
        self.ed_text = QLineEdit(); self.ed_text.setPlaceholderText("Chữ hiện trên clip...")
        for w in (self.sp_start, self.sp_end, self.sp_speed):
            w.valueChanged.connect(self.on_edit)
        self.ed_text.textChanged.connect(self.on_edit)
        self.music_lbl = QLabel("Chưa có nhạc nền")
        b_music = QPushButton("♪ Chọn nhạc nền")
        b_music.clicked.connect(self.pick_music)
        self.vol = QSlider(Qt.Horizontal); self.vol.setRange(0, 100); self.vol.setValue(30)
        form = QFormLayout()
        form.addRow("Bắt đầu", self.sp_start); form.addRow("Kết thúc", self.sp_end)
        form.addRow("Tốc độ", self.sp_speed); form.addRow("Chữ", self.ed_text)
        form.addRow(b_music); form.addRow(self.music_lbl); form.addRow("Âm lượng nhạc", self.vol)

        # --- Timeline ---
        self.tl = QListWidget()
        self.tl.setFlow(QListView.LeftToRight)
        self.tl.setWrapping(False)
        self.tl.setDragDropMode(QAbstractItemView.InternalMove)
        self.tl.setDefaultDropAction(Qt.MoveAction)
        self.tl.setFixedHeight(100)
        self.tl.currentItemChanged.connect(self.on_select)
        b_split, b_del, b_exp = QPushButton("✂ Cắt đôi tại vị trí phát"), QPushButton("🗑 Xóa clip"), QPushButton("⬇ Xuất video")
        b_exp.setStyleSheet("background:#00c2a8;color:#000;font-weight:bold")
        b_split.clicked.connect(self.split)
        b_del.clicked.connect(self.delete)
        b_exp.clicked.connect(self.export)

        # --- Bố cục ---
        def wrap(layout, width=None):
            w = QWidget(); w.setLayout(layout)
            if width: w.setFixedWidth(width)
            return w
        left = QVBoxLayout(); left.addWidget(QLabel("Thư viện")); left.addWidget(self.bin)
        left.addWidget(b_imp); left.addWidget(b_add)
        center = QVBoxLayout(); center.addWidget(self.video, 1)
        row = QHBoxLayout(); row.addWidget(self.play_btn); row.addWidget(self.seek, 1); center.addLayout(row)
        right = QVBoxLayout(); right.addWidget(QLabel("Thuộc tính clip")); right.addLayout(form); right.addStretch()
        top = QHBoxLayout(); top.addWidget(wrap(left, 230)); top.addWidget(wrap(center), 1); top.addWidget(wrap(right, 280))
        tools = QHBoxLayout(); tools.addWidget(b_split); tools.addWidget(b_del); tools.addStretch(); tools.addWidget(b_exp)
        main = QVBoxLayout(); main.addLayout(top, 1)
        main.addWidget(QLabel("Timeline (kéo thả để đổi thứ tự)")); main.addWidget(self.tl); main.addLayout(tools)
        self.setCentralWidget(wrap(main))

        if not shutil.which("ffmpeg"):
            QMessageBox.warning(self, "Thiếu FFmpeg", "Chưa tìm thấy FFmpeg trong PATH.\nTải tại https://www.gyan.dev/ffmpeg/builds/ rồi thêm vào PATH.")

    # ---------- Phát ----------
    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            c = self.clips.get(self.cur)
            if c and not (c["start"] * 1000 <= self.player.position() < c["end"] * 1000):
                self.player.setPosition(int(c["start"] * 1000))
            self.player.play()

    def on_pos(self, pos):
        if not self.seek.isSliderDown():
            self.seek.setValue(pos)
        c = self.clips.get(self.cur)
        if c and self.player.playbackState() == QMediaPlayer.PlayingState and pos >= c["end"] * 1000:
            self.player.pause()

    def on_status(self, st):
        if st == QMediaPlayer.LoadedMedia and self.pending_seek is not None:
            self.player.setPosition(self.pending_seek)
            self.pending_seek = None

    # ---------- Thư viện / timeline ----------
    def import_media(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn video", "", "Video (*.mp4 *.mov *.mkv *.avi *.webm)")
        for f in files:
            it = QListWidgetItem(os.path.basename(f)); it.setData(Qt.UserRole, f); self.bin.addItem(it)

    def add_to_timeline(self):
        it = self.bin.currentItem()
        if not it:
            return
        path = it.data(Qt.UserRole)
        dur, has_a = probe(path)
        if not dur:
            QMessageBox.warning(self, "Lỗi", "Không đọc được video này (cần FFmpeg/ffprobe).")
            return
        c = dict(path=path, name=os.path.basename(path), dur=dur, audio=has_a,
                 start=0.0, end=dur, speed=1.0, text="")
        self.insert_clip(c, self.tl.count())

    def insert_clip(self, c, row):
        cid = next(self.ids); self.clips[cid] = c
        item = QListWidgetItem(label(c)); item.setData(Qt.UserRole, cid); item.setSizeHint(QSize(120, 64))
        self.tl.insertItem(row, item); self.tl.setCurrentItem(item)

    def on_select(self, item, _prev=None):
        if not item:
            self.cur = None
            return
        self.cur = item.data(Qt.UserRole); c = self.clips[self.cur]
        for w, v in ((self.sp_start, c["start"]), (self.sp_end, c["end"]), (self.sp_speed, c["speed"])):
            w.blockSignals(True); w.setMaximum(c["dur"]) if w is not self.sp_speed else None
            w.setValue(v); w.blockSignals(False)
        self.ed_text.blockSignals(True); self.ed_text.setText(c["text"]); self.ed_text.blockSignals(False)
        self.pending_seek = int(c["start"] * 1000)
        self.player.setSource(QUrl.fromLocalFile(c["path"]))
        self.player.pause()

    def on_edit(self, *_):
        c = self.clips.get(self.cur)
        if not c:
            return
        c["start"], c["end"] = self.sp_start.value(), max(self.sp_end.value(), self.sp_start.value() + 0.1)
        c["speed"], c["text"] = self.sp_speed.value(), self.ed_text.text()
        self.tl.currentItem().setText(label(c))

    def split(self):
        c = self.clips.get(self.cur)
        if not c:
            return
        t = self.player.position() / 1000
        if not (c["start"] + 0.1 < t < c["end"] - 0.1):
            QMessageBox.information(self, "Cắt đôi", "Hãy tua video tới giữa đoạn clip rồi bấm cắt.")
            return
        row = self.tl.currentRow()
        new = dict(c, start=t)
        c["end"] = t
        self.tl.currentItem().setText(label(c))
        self.insert_clip(new, row + 1)

    def delete(self):
        row = self.tl.currentRow()
        if row >= 0:
            self.clips.pop(self.tl.takeItem(row).data(Qt.UserRole), None)

    def pick_music(self):
        f, _ = QFileDialog.getOpenFileName(self, "Chọn nhạc", "", "Audio (*.mp3 *.wav *.m4a *.aac)")
        if f:
            self.music = f; self.music_lbl.setText("♪ " + os.path.basename(f))

    # ---------- Xuất ----------
    def export(self):
        items = [self.clips[self.tl.item(i).data(Qt.UserRole)] for i in range(self.tl.count())]
        if not items:
            QMessageBox.warning(self, "Xuất video", "Timeline đang trống."); return
        out, _ = QFileDialog.getSaveFileName(self, "Xuất video", "video.mp4", "MP4 (*.mp4)")
        if not out:
            return
        self.player.pause()
        tmp = tempfile.mkdtemp()
        dlg = QProgressDialog("Đang xuất video...", None, 0, len(items) + 1, self)
        dlg.setWindowModality(Qt.WindowModal); dlg.show()
        try:
            parts = []
            for i, c in enumerate(items):
                dlg.setValue(i); QApplication.processEvents()
                sp = c["speed"]
                vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
                      f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,setpts=PTS/{sp}")
                if c["text"].strip():
                    tf = os.path.join(tmp, f"t{i}.txt")
                    with open(tf, "w", encoding="utf-8") as fh:
                        fh.write(c["text"])
                    tfe = tf.replace("\\", "/").replace(":", "\\:")
                    vf += (f",drawtext=fontfile='{FONT}':textfile='{tfe}':fontcolor=white:fontsize=56:"
                           "borderw=3:bordercolor=black:x=(w-text_w)/2:y=h-text_h-60")
                part = os.path.join(tmp, f"p{i}.mp4")
                cmd = ["ffmpeg", "-y", "-ss", str(c["start"]), "-to", str(c["end"]), "-i", c["path"]]
                if not c["audio"]:
                    cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                            "-map", "0:v", "-map", "1:a", "-shortest"]
                cmd += ["-vf", vf, "-af", f"aresample=44100,atempo={sp}", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-ar", "44100", "-ac", "2", part]
                run(cmd); parts.append(part)
            lst = os.path.join(tmp, "list.txt")
            with open(lst, "w", encoding="utf-8") as fh:
                fh.write("".join(f"file '{p.replace(chr(92), '/')}'\n" for p in parts))
            joined = os.path.join(tmp, "joined.mp4")
            run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])
            if self.music:
                v = self.vol.value() / 100
                run(["ffmpeg", "-y", "-i", joined, "-stream_loop", "-1", "-i", self.music,
                     "-filter_complex",
                     f"[1:a]volume={v}[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0[a]",
                     "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", out])
            else:
                shutil.copy(joined, out)
            dlg.setValue(len(items) + 1)
            QMessageBox.information(self, "Xong", f"Đã xuất video:\n{out}")
        except Exception as e:
            dlg.close()
            QMessageBox.critical(self, "Lỗi khi xuất", str(e))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion"); app.setStyleSheet(STYLE)
    win = Main(); win.show()
    sys.exit(app.exec())
