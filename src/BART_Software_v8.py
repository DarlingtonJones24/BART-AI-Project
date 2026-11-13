from PIL.Image import Transform
import numpy.linalg as la
import os
import marshal
from pathlib import Path
import datetime
from timeit import default_timer as timer
import numpy as np
import depthai as dai
from depthai import CameraControl
import math
import socket
import time
import zipfile
import shutil
from collections import deque
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter
from depthai_nodes.node import ParsingNeuralNetwork
import xml.etree.ElementTree as ET
import threading
import queue
import re

from get_label import get_label_xml, save_label_xml
from fill_label import production_expected_values, non_applicable_label_fields

print("depthai version: ", dai.__version__)


def select_bart_label_reference(fields):
    """Choose the BART label from Labeller1/2 without guessing when ambiguous."""
    labellers = {
        str(key).lower(): (str(key), str(value).strip())
        for key, value in fields.items()
        if str(key).lower().startswith("labeller") and str(value).strip()
    }
    configured_slot = os.environ.get("BART_LABELLER_SLOT", "").strip()
    if configured_slot:
        if configured_slot not in {"1", "2"}:
            raise ValueError("BART_LABELLER_SLOT must be 1 or 2")
        selected = labellers.get(f"labeller{configured_slot}")
        if selected is None:
            raise ValueError(f"The message has no value in Labeller{configured_slot}")
        return selected
    if len(labellers) == 1:
        return next(iter(labellers.values()))
    if not labellers:
        raise ValueError("The production message contains no label reference")
    raise ValueError(
        "The message contains multiple labeller references; set "
        "BART_LABELLER_SLOT to 1 or 2 to select the BART-connected label"
    )


def save_capture_label_lookup(save_dir, photo_number, message_xml, label_lookup):
    """Save the production message together with its full database label XML."""
    root = ET.Element("BARTLabelLookup", attrib={
        "photo": str(photo_number),
        "LabellerField": label_lookup["labeller_field"],
        "LabelName": label_lookup["label_name"],
        "LabelFormatName": label_lookup["format_name"],
        "LabelXMLFile": Path(label_lookup["label_xml_path"]).name,
    })
    production = ET.SubElement(root, "ProductionMessage")
    production.append(ET.fromstring(message_xml))
    database_label = ET.SubElement(root, "DatabaseLabel")
    database_label.append(ET.fromstring(label_lookup["format_xml"]))
    try:
        ET.indent(root, space="  ")
    except AttributeError:
        pass
    out_file = Path(save_dir) / f"captured_foto_{photo_number}_label_lookup.xml"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(out_file, encoding="utf-8", xml_declaration=True)
    return out_file


# Darlington Jones: receive production XML and pass it to BART's camera loop.
# The sender must close each connection after sending one message.
def start_bart_xml_receiver(message_queue, host="0.0.0.0", port=7000):
    def listen_for_messages():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind((host, port))
                server.listen()
                print(f"Listening for BART XML on {host}:{port}")

                while True:
                    connection, address = server.accept()
                    too_large = False
                    with connection:
                        message = bytearray()
                        while True:
                            chunk = connection.recv(4096)
                            if not chunk:
                                break
                            message.extend(chunk)
                            if len(message) > 1_000_000:
                                too_large = True
                                break

                    if too_large:
                        print(f"Ignored message from {address}: larger than 1 MB")
                        continue

                    try:
                        xml_text = message.decode("utf-8").strip()
                        root = ET.fromstring(xml_text)
                        if root.tag.lower() != "data":
                            raise ValueError("Expected a <data> XML message")

                        fields = dict(root.attrib)
                        labellers = {
                            name: value.strip()
                            for name, value in fields.items()
                            if name.lower().startswith("labeller") and value.strip()
                        }
                        if not fields.get("Plu_Number") or not labellers:
                            raise ValueError("Message needs Plu_Number and a Labeller field")

                        message_queue.put({"fields": fields, "xml": xml_text})
                        print(
                            f"Received product {fields['Plu_Number']} "
                            f"with label reference(s) {labellers}"
                        )
                    except (UnicodeDecodeError, ET.ParseError, ValueError) as error:
                        print(f"Ignored message from {address}: {error}")
        except OSError as error:
            print(f"Could not start XML receiver on {host}:{port}: {error}")

    thread = threading.Thread(target=listen_for_messages, daemon=True)
    thread.start()
    return thread


def run_bart_receiver_demo():
    """Run only the TCP/XML receiver so it can be demonstrated without BART hardware."""
    received_messages = queue.Queue()
    receiver_thread = start_bart_xml_receiver(received_messages)
    print("Receiver-only demo: database lookup and camera processing are skipped.")
    print("Send one production XML message to this PC on port 7000. Press Ctrl+C to stop.")

    try:
        while receiver_thread.is_alive():
            try:
                message = received_messages.get(timeout=0.5)
            except queue.Empty:
                continue

            fields = message["fields"]
            labellers = {
                name: value
                for name, value in fields.items()
                if name.lower().startswith("labeller")
            }
            print("\nReceiver proof: valid XML received and read")
            print(f"PLU / product number: {fields.get('Plu_Number', '(not provided)')}")
            print(f"Product name: {fields.get('Plu_Name', fields.get('Product_Name', fields.get('ProductName', '(not provided)')))}")
            print(f"Label reference(s): {labellers}")
            print("All message fields:")
            for name, value in fields.items():
                print(f"  {name}: {value}")
            print("Original XML:")
            print(message["xml"])
    except KeyboardInterrupt:
        print("\nReceiver demo stopped.")


def main():
    XML_map = "XML_map/XML_data.xml"

    global rec_model_w, rec_model_h, start_abs, eind_abs, tekst_dict, start, eind_berekening
    global start_signaal, eind_signaal, start_verw_nn, eind_verw_nn, start_XML_bereken, eind_XML_bereken
    global tel_foto, verwerking_model_goed
    global frame_color, teller, aantal_goed
    
    
    global HOST, PORT, THRESH_HIGH, THRESH_LOW, MIN_DETECTIONS, COOLDOWN_SEC, STABLE_FRAMES
    # FIX (v2.3): read_teken_alone() writes the position result to the module
    # variable etiket_binnen_grenzen_1, but main() used its own local copy, so
    # the final decision never saw the result and could never approve a pack.
    global etiket_binnen_grenzen_1
    global last_capture, history, armed, IMAGE_FOLDER, ZIP_PATH, IMAGE_FOLDER2, ZIP_PATH2
    ##### configuraties model #################
    HOST = '10.31.79.12'     # <-- IP of your HOST computer
    PORT = 9999
    local_test_mode = os.environ.get("BART_LOCAL_TEST_MODE") == "1"
    if local_test_mode:
        print("Local test mode: uploads and reject signals are disabled")

    if os.environ.get("BART_RECEIVER_ONLY") == "1":
        run_bart_receiver_demo()
        return
    
   # Model did not give any error
    verwerking_model_goed = True
    
    # configuration trigger function
    THRESH_HIGH = 0.70          # anything above this value -> take a photo
    THRESH_LOW  = 1.10          # optional rearm to prevent flapping
    MIN_DETECTIONS = 1          # minimum number of detections you require
    COOLDOWN_SEC = 0.0          # take a photo no more than once every 0.X seconds
    STABLE_FRAMES = 0           # number of consecutive frames that must meet the requirement
    
    
    last_capture = 0.0
    history = deque(maxlen=STABLE_FRAMES)
    armed = True  # for hysteresis state machine
    
     # Keep capture artifacts beside the project, independent of the shell's
    # current working directory. Photos/messages go to output1; result XML goes
    # to output2.
    project_dir = Path(__file__).resolve().parent.parent
    IMAGE_FOLDER = str(project_dir / "output1")
    ZIP_PATH = str(project_dir / "output1.zip")
    IMAGE_FOLDER2 = str(project_dir / "output2")
    # FIX (v2.1): names of label fields whose OCR crop comes straight from the
    # YOLO field detection (instead of the calculated template position).
    detected_field_crops = set()
    # FIX (v4): on the packing line the label never lies upside down. Reading
    # the 180-degree rotated crop only produced wrong candidates (e.g. '898'
    # for 8,63) and doubled the OCR time. Set BART_UPRIGHT_ONLY=0 to read both.
    UPRIGHT_ONLY = os.environ.get("BART_UPRIGHT_ONLY", "1") == "1"
    CANDIDATES_PER_FIELD = 3 if UPRIGHT_ONLY else 6
    # FIX (v4): every capture is appended to test_results/results_log.csv (one
    # row per field) and its crops + photo are kept, so accuracy can be
    # measured over many captures with tools/summarize_results.py.
    TEST_RESULTS_DIR = project_dir / "test_results"

    def log_capture_result(foto_nr, label_lookup, field_names, expected_values,
                           read_values, field_matches, field_consensus_list,
                           rotation_ok, position_ok, approved, status):
        import csv
        try:
            TEST_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            run_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            csv_path = TEST_RESULTS_DIR / "results_log.csv"
            new_file = not csv_path.exists()
            label_name = (label_lookup or {}).get("label_name", "")
            with open(csv_path, "a", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle, delimiter=";")
                if new_file:
                    writer.writerow([
                        "run_id", "photo", "label", "field", "expected", "read",
                        "match", "consensus", "rotation_ok", "position_ok",
                        "approved", "status", "upright_only",
                    ])
                for position, field_name in enumerate(field_names):
                    writer.writerow([
                        run_id, foto_nr, label_name, field_name,
                        expected_values[position] if position < len(expected_values) else "",
                        read_values[position] if position < len(read_values) else "",
                        bool(field_matches[position]) if position < len(field_matches) else False,
                        bool(field_consensus_list[position]) if position < len(field_consensus_list) else False,
                        bool(rotation_ok), bool(position_ok), bool(approved), status,
                        UPRIGHT_ONLY,
                    ])
            # Keep this capture's crops and photo (output1 is cleared each capture).
            keep_dir = TEST_RESULTS_DIR / "captures" / f"{run_id}_foto{foto_nr}"
            keep_dir.mkdir(parents=True, exist_ok=True)
            debug_dir = Path(IMAGE_FOLDER) / "ocr_debug" / f"capture_{foto_nr}"
            if debug_dir.exists():
                for crop in debug_dir.glob("*_crop.png"):
                    shutil.copy2(crop, keep_dir / crop.name)
            photo = Path(IMAGE_FOLDER) / f"captured_foto_{foto_nr}.jpg"
            if photo.exists():
                shutil.copy2(photo, keep_dir / photo.name)
            print(f"Test result logged: {csv_path}")
        except Exception as error:
            print(f"Could not log test result: {error}")
    # FIX (v2.2): the label box as detected (not rotated), used by the
    # position check: [min_x, max_x, min_y, max_y] in pixels.
    current_label_box = []

    def extract_field_value(text, field_name):
        # FIX (v2.3): pick the value with the expected shape out of the OCR text.
        text = str(text)
        name = str(field_name).casefold()
        if "weight" in name or "gewicht" in name:
            pattern = r"\d+\s*[,.]\s*\d{3}"          # 0,400
            pick_last = False
        elif "date" in name or "datum" in name:
            pattern = r"\d{2}\s*\D?\s*\d{2}\s*\D?\s*\d{2}(?:\d{2})?"   # 23-07-25
            pick_last = False
        elif any(token in name for token in ("unit", "emark", "/kg", "per kg")):
            pattern = r"(?<![\d,.])\d+\s*[,.]\s*\d{2}(?!\d)"   # 8,63 (price per kg)
            pick_last = False
        elif "price" in name or "prijs" in name:
            pattern = r"(?<![\d,.])\d+\s*[,.]\s*\d{2}(?!\d)"   # 3,99 (pack price is right-most)
            pick_last = True
        else:
            return text
        cleaned = text.replace("o", "0").replace("O", "0")
        # FIX (v5): '0,3308,63' (weight and price per kg read as one word)
        # -> '0,330 8,63', so both numbers can be found.
        cleaned = re.sub(r"(\d[,.]\d{3})(?=\d)", r"\1 ", cleaned)
        matches = re.findall(pattern, cleaned)
        if not matches:
            # FIX (v3): a reading without the right shape (e.g. upside-down
            # '898' for 8,63) is not a valid candidate, so it cannot win the vote.
            return ""
        return matches[-1] if pick_last else matches[0]

    def ink_threshold(gray):
        # FIX (v8): only real printed ink counts as text. The purple stripes of
        # the label picture are much lighter; counting them merged the header
        # '(MAX. 4°C)' with the date, which was then read as '26-07-25'.
        hist, _ = np.histogram(gray, bins=256, range=(0, 256))
        total = gray.size; sum_total = float(np.dot(np.arange(256), hist))
        sum_b = 0.0; w_b = 0.0; best = 0.0; t_best = 0
        for t in range(256):
            w_b += hist[t]
            if w_b == 0: continue
            w_f = total - w_b
            if w_f == 0: break
            sum_b += t * hist[t]
            m_b = sum_b / w_b; m_f = (sum_total - sum_b) / w_f
            v = w_b * w_f * (m_b - m_f) ** 2
            if v > best: best, t_best = v, t
        ink = gray[gray < t_best]
        if ink.size == 0: return float(t_best)
        return min(float(t_best), float(np.percentile(ink, 60)) + 15)

    def straighten_crop(img, max_angle=20.0, step=0.5, min_angle=3.0):
        # FIX (v6): a pack turned on the belt gives a slanted crop (13 degrees
        # in test 5), which made OCR read '60,330'. Find the angle that makes
        # the text rows sharpest and rotate the crop back. Small angles
        # (< 3 degrees) are left alone so straight crops do not change.
        gray = np.asarray(img.convert("L"), dtype=np.float32)
        mask = Image.fromarray(((gray < ink_threshold(gray)) * 255).astype(np.uint8))
        best_angle, best_score = 0.0, -1.0
        for angle in np.arange(-max_angle, max_angle + step / 2, step):
            rotated = np.asarray(
                mask.rotate(float(angle), resample=Image.BILINEAR, expand=False, fillcolor=0),
                dtype=np.float32,
            )
            score = float(np.var(rotated.sum(axis=1)))
            if score > best_score:
                best_score, best_angle = score, float(angle)
        if abs(best_angle) < min_angle:
            return img, 0.0
        background = tuple(
            int(v) for v in np.median(np.asarray(img.convert("RGB")).reshape(-1, 3), axis=0)
        )
        return img.rotate(best_angle, resample=Image.BICUBIC, expand=True, fillcolor=background), best_angle

    def keep_value_line(img):
        # FIX (v6): keep only the main line of text (the printed value), so a
        # header like 'GEWICHT IN KG' or a ruled line is not read with it.
        gray = np.asarray(img.convert("L"), dtype=np.float32)
        dark = gray < ink_threshold(gray)
        height, width = dark.shape
        rows = dark.sum(axis=1)
        if rows.max() <= 0:
            return img
        rule = rows > 0.6 * width
        if (~rule).any() and rows[~rule].max() > 0:
            text_rows = (rows > 0.08 * rows[~rule].max()) & ~rule
        else:
            return img
        runs, start = [], None
        for index, flag in enumerate(text_rows):
            if flag and start is None:
                start = index
            elif not flag and start is not None:
                runs.append((start, index)); start = None
        if start is not None:
            runs.append((start, height))
        runs = [run for run in runs if run[1] - run[0] >= max(4, height * 0.12)]
        if not runs:
            return img
        top, bottom = max(runs, key=lambda run: dark[run[0]:run[1]].sum())
        # v7: more room below the digits than above. Commas hang below the
        # digits; with 25% the comma in '0,330' was cut off on a turned pack.
        line_height = bottom - top
        pad_top = max(3, int(round(line_height * 0.30)))
        pad_bottom = max(5, int(round(line_height * 0.60)))
        top, bottom = max(0, top - pad_top), min(height, bottom + pad_bottom)
        if bottom - top < 8:
            return img
        return img.crop((0, top, width, bottom))

    def is_unit_price_field(field_name):
        name = str(field_name).casefold()
        return any(token in name for token in ("unit", "emark", "/kg", "per kg"))

    def detection_class_for_field(field_name):
        # YOLO classes in this model: 0 = date, 1 = label, 2 = weight, 3 = price, 4 = package
        name = str(field_name).casefold()
        if "weight" in name or "gewicht" in name:
            return 2
        if "date" in name or "datum" in name:
            return 0
        if ("price" in name or "prijs" in name) and not any(
            token in name for token in ("unit", "emark", "/kg", "per kg")
        ):
            return 3
        return None
    ZIP_PATH2 = str(project_dir / "output2.zip")
    
    
    def all_confident(detections, thr: float, min_dets: int = 1) -> bool:
        if len(detections) < min_dets:
            return False
        # all() is already short-circuited and fast enough
        return all(d.confidence >= thr for d in detections)
    
    def should_capture(detections) -> bool:
        global armed, last_capture
        # Hysteresis: first "arms" below low threshold, then only go off above high threshold
        if armed:
            ok = all_confident(detections, THRESH_HIGH, MIN_DETECTIONS)
            history.append(ok)
            ready = len(history) == history.maxlen and all(history)
            if ready and (time.monotonic() - last_capture) > COOLDOWN_SEC:
                armed = False
                last_capture = time.monotonic()
                return True
            return False
        else:
            # reset “armed” once the system falls back below the low threshold
            if not all_confident(detections, THRESH_LOW, MIN_DETECTIONS):
                armed = True
            return False
    
    def otsu_threshold(gray):
        # Make sure it's grayscale
        ###gray = pil_img.convert("L")
        img = np.array(gray)
    
        # Calculate histogram (0–255)
        hist, _ = np.histogram(img, bins=256, range=(0, 256))
    
        # Total number of pixels
        total = img.size
    
        sum_total = np.dot(np.arange(256), hist)  # some of pixel values
        sum_background = 0
        weight_background = 0
        max_var = 0
        threshold = 0
    
        for t in range(256):
            weight_background += hist[t]
            if weight_background == 0:
                continue
            weight_foreground = total - weight_background
            if weight_foreground == 0:
                break
    
            sum_background += t * hist[t]
            mean_bg = sum_background / weight_background
            mean_fg = (sum_total - sum_background) / weight_foreground
    
            # Between-class variance
            var_between = weight_background * weight_foreground * (mean_bg - mean_fg) ** 2
    
            if var_between > max_var:
                max_var = var_between
                threshold = t
    
        # Applying the threshold
        binary = (img > threshold) * 255
        return Image.fromarray(np.uint8(binary))
    
    class OCRAnnotationNode(dai.node.ThreadedHostNode):
        def __init__(self):
            super().__init__()
    
            self.input = self.createInput()
            self.passthrough = self.createInput()
    
            self.frame_output = self.createOutput()
            self.text_annotations_output = self.createOutput()
    
        def run(self):
            while self.isRunning():
                text_descriptions = self.input.get()
                passthrough_frame = self.passthrough.get()
    
                detections_list = text_descriptions.reference_data.detections
                recognitions_list = text_descriptions.gathered
    
                w, h = passthrough_frame.getWidth(), passthrough_frame.getHeight()
    
                if len(recognitions_list) >= 1:
                    annotation_helper = AnnotationHelper()
    
                    for i, recognition in enumerate(recognitions_list):
                        detection = detections_list[i]
                        points = detection.rotated_rect.getPoints()
    
                        text_line = ""
                        for text, score in zip(recognition.classes, recognition.scores):
                            if len(text) <= 2 or score < 0.25:
                                continue
    
                            text_line += text + " "
    
                        size = int(points[3].y * h - points[0].y * h)
                        annotation_helper.draw_text(
                            text_line, [points[3].x + 0.02, points[3].y + 0.02], size=size
                        )
    
                    annotations = annotation_helper.build(
                        text_descriptions.getTimestamp(), text_descriptions.getSequenceNum()
                    )
    
                self.frame_output.send(passthrough_frame)
                if len(recognitions_list) >= 1:
                    self.text_annotations_output.send(annotations)
    
    # This code recognizes the corner and sorts and filters all bounding boxes. It also displays the visualizer, and you press 's' to take a picture.
    
    def hoeken_box_sorteren(box):
        #Make sure the coordinates are float type
        x_min = float(box[0])
        x_max = float(box[1])
        y_min = float(box[2])
        y_max = float(box[3])
    
        # If the box variable is a torch, convert it to a list
        xy1 = np.array([x_min,y_min], dtype=np.float32)   # Left top
        xy4 = np.array([x_min,y_max], dtype=np.float32)   # Left bottom
        xy2 = np.array([x_max,y_min], dtype=np.float32)  # Right top
        xy3 = np.array([x_max,y_max], dtype=np.float32)  # Right bottom
    
        # Determine sorted box
        box_gesorteerd = np.array([xy1, xy2, xy3, xy4], dtype=np.float32)
        
        return box_gesorteerd
        
    # Ensure the best detection is used for the label and text classes.
    
# Sometimes multiple detections are found even though the object only appears once in an image.
    ################################################################################################################
    def filter_lijst_obb(gedetecteerde_klassen, config_scores, rechthoeken):
    
       # Lists to keep track of the best detections per classn
        unieke_klassen = []                                 # ist forr unieke klassen
        unieke_config = []                                  #List of associated confidence scores of the detectede klassen
        unieke_rechthoeken = []                             #List of associated bounding boxesn (rechthoeken)
    
       # Loop through all detected classes, confidence scores, and rectanglesn
        for klasse, config, rechthoek in zip(gedetecteerde_klassen, config_scores, rechthoeken):
           # If the class is not already in the list of unique classest
            if klasse not in unieke_klassen:
               # Add the class, associated confidence score and rectangle to the respective listsn
                unieke_klassen.append(klasse)
                unieke_config.append(config)
                unieke_rechthoeken.append(rechthoek)
           # If the class is already in the list, the confidence scores of the bougie boxes are compared with each othern
            else:
                index = unieke_klassen.index(klasse)       # Index of the current klasse in the listt
               # If the current confidence score is higher than the previous one, update the listsn
                if config > unieke_config[index]:
                    unieke_config[index] = config
                    unieke_rechthoeken[index] = rechthoek
    
        return unieke_klassen, unieke_config, unieke_rechthoeken
    
    def controle_etiket_binnen_grenzen(hoekpunten_vak_etiket, min_x, max_x, min_y, max_y):
       # Bounding box cornersn
    
        x_val, y_val = zip(*hoekpunten_vak_etiket)
    
       # Limits of the subjectk
        grens_links = min(x_val)
        grens_rechts = max(x_val)
        grens_boven = min(y_val)
        grens_onder = max(y_val)
    
        # The detected label rectangle must fit within the allowed label area.
        # Inclusive comparisons avoid rejecting an edge on the boundary from pixel rounding.
        binnen_x = min_x >= grens_links and max_x <= grens_rechts
        binnen_y = min_y >= grens_boven and max_y <= grens_onder
        print(
            "Label position bounds: "
            f"detected x=({min_x:.1f}, {max_x:.1f}), y=({min_y:.1f}, {max_y:.1f}); "
            f"allowed x=({grens_links:.1f}, {grens_rechts:.1f}), "
            f"y=({grens_boven:.1f}, {grens_onder:.1f}); inside={binnen_x and binnen_y}"
        )
        return binnen_x and binnen_y
    
        return binnen_x and binnen_y
    
    def rotate(midden, punt, hoek):
       #Rotate the point around the given center by a given angle
        
        #Angle must be given in radiansn
        ox, oy = midden
        px, py = punt
    
        qx = ox + math.cos(hoek) * (px - ox) - math.sin(hoek) * (py - oy)
        qy = oy + math.sin(hoek) * (px - ox) + math.cos(hoek) * (py - oy)
        return int(qx), int(qy)
    
    # hoek_vinden_simpel(berekent hoek), rotate(roteert hoeken) 
    def hoek_vinden_simpel(unieke_klassen_obb, unieke_rechthoeken_obb, afb_obb):
        #search for date and label in unieke_klassen
        Roteren = False
    
        
        index = 0
        for klas in unieke_klassen_obb:
            if klas == 2: # 2 is Gewic/Weightht
                x4_gewicht, y4_gewicht = unieke_rechthoeken_obb[index][3]
                x2_gewicht, y2_gewicht = unieke_rechthoeken_obb[index][1]
            elif klas == 3: # 3 is Pri/Pricejs
                x4_prijs, y4_prijs = unieke_rechthoeken_obb[index][3]
                x2_prijs, y2_prijs = unieke_rechthoeken_obb[index][1]
            index += 1
    
        x_gewicht = (x4_gewicht + x2_gewicht)/2
        y_gewicht = (y4_gewicht + y2_gewicht)/2
        x_prijs = (x4_prijs + x2_prijs)/2
        y_prijs = (y4_prijs + y2_prijs)/2
        delta_x = x_gewicht - x_prijs
        delta_y = y_prijs - y_gewicht                        
        hoek = np.arctan(delta_y/delta_x)                    in radiansen
        correctie_nummer = 2 #was 3                          # This will make the rotated image slightly skewed.s.
        correctie_factor = 3 #was 3                               # This is a correction to how much the image is rotatedid
        rotatie = ((hoek) * 180 / correctie_factor) * -1 #- correctie_nummer          # Greater than 20 / less than -20 should not be includeden
        # als hoek
        if 3 < rotatie < -2:  #
            print("✅ Image is rotated properly")
            afb_orig = afb_obb
        elif rotatie < -40:
            print("reject⚠️: label rotated too much")
            afb_orig = afb_obb
        elif rotatie > 40:
            print("reject⚠️: label rotated too much")
            afb_orig = afb_obb
        else:
         #Here the frame needs to be rotated (maybe a callback that does this and then outputs it back into the model?)?)
            print("⚠️ Image is not rotated properly, rotate the detections")
          # Save image?????
            Roteren = True
    
        print("corner: ", hoek)
        print("rotation: ", rotatie)
      # The rotation should be used to rotate the frame, but only if the rotation exceeds a certain threshold.
        
# This threshold ensures that the model doesn't rerun for very small rotations.en
        return Roteren, hoek, rotatie, afb_obb
        
    
    def parse_xml(xml_text=None):
     # Read the startup XML file, or parse a label format fetched from SQL.
        if xml_text is None:
            root = ET.parse(XML_map).getroot()
        else:
            root = ET.fromstring(xml_text)
        
        
        etiket_prod = []
        for prop in root.findall("property"):
            if prop.attrib['name'] == 'RotateAngle':
                RotateAngle = prop.attrib['value']
                etiket_prod.append(RotateAngle)
            elif prop.attrib['name'] == 'Width':
                Width = prop.attrib['value']
                etiket_prod.append(Width)
            elif prop.attrib['name'] == 'Height':
                Height = prop.attrib['value']
                etiket_prod.append(Height)
        #print(f"Item gevonden op positie Width={Width}, Height={Height}, RotateAngle={RotateAngle}")
        #print(etiket)
        labels = {}
        tekst = {}
        for item in root.find('items').findall('item'):
         # Find the X and Y properties within each ittem
            x, y = None, None
            Width, Height = None, None
            Field, ID, Text = None, None, None
            for prop in item.findall('property'):
                if prop.attrib['name'] == 'X':
                    x = float(prop.attrib['value'])
                elif prop.attrib['name'] == 'Y':
                    y = float(prop.attrib['value'])
                elif prop.attrib['name'] == 'Width':
                    Width = float(prop.attrib['value'])
                elif prop.attrib['name'] == 'Height':
                    Height = float(prop.attrib['value'])
                elif prop.attrib['name'] == 'ID':
                    ID = int(prop.attrib['value']) #Field
                elif prop.attrib['name'] == 'Field':
                    Field = prop.attrib['value']
                elif prop.attrib['name'] == 'Text':
                    Text = prop.attrib['value']
                    #print(f"tekst gevonden in XML: {Text}")
            
         #Make sure that the coordinates for each item are listed hereörd
            if None not in (x, y, Width, Height, Field, Text):
                labels[Field] = [x,y,Width,Height]
                tekst[Field] = Text

        # Process the common price-label row from left to right, then the
        # best-before date below it. Keep coordinates and template text keyed
        # together so result validation cannot drift to another field.
        def reading_priority(field_name):
            name = str(field_name).casefold()
            if "weight" in name or "gewicht" in name:
                return 0
            if "emark" in name or "unit price" in name or "price/kg" in name or "prijs/kg" in name:
                return 1
            if "pack price" in name or name.strip() in {"price", "prijs"}:
                return 2
            if "best before" in name or "date" in name or "datum" in name:
                return 3
            return 4

        ordered_fields = sorted(
            labels,
            key=lambda field: (reading_priority(field), list(labels).index(field)),
        )
        labels = {field: labels[field] for field in ordered_fields}
        tekst = {field: tekst[field] for field in ordered_fields}
        return labels, etiket_prod, tekst
    
    
    def xml_box(format_hoek, etiket_afb, labels, Width, Height, hoek, rotatie, afb_obb_1):
        #if format_hoek != "0":
        #    #print("Alleen '0' ondersteund in deze vereenvoudigde versie.")
        #    return
    
        correcte_rechthoeken = []
        
        #print("🟢 Start xml_box with angle 0")0")
        y_start, y_end, x_start, x_end = etiket_afb
    
        # Rcropden
        roi = afb_obb_1[y_start:y_end, x_start:x_end]
        roi_height, roi_width = roi.shape[:2]
        #print(f"ROI size: {roi_width}x{roi_height}")
    
        # Dimensions of the label from XMLXML
        etiket_width = int(Width)
        etiket_height = int(Height)
    
        #scale factorsren (etiket → ROI)
        scale_x = roi_width / etiket_height# swapped by -90°90°
        scale_y = roi_height / etiket_width
    
        img_height, img_width = afb_obb_1.shape[:2]
    
        x1,y1,x2,y2,x3,y3,x4,y4 = x_start,y_start,x_end,y_start,x_end,y_end,x_start,y_end
        #print("na xy aanmaken")
        points = [(x1,y1),(x2,y2),(x3,y3),(x4,y4)]
    
        etiket = []
    
        midden = (x1 + (x2 - x1) / 2, y1 + (y3 - y1) / 2) #centre 
        rot_box = []
        for punt in points:
            rot_punt = rotate(midden, punt, hoek)
            rot_box.append(rot_punt)
        #print(f"rotatie_box_etiket = {rot_box}")
        etiket.append(rot_box)
    
    
        label_items = list(labels.items())
        #label_lijst, confid_lijst, rechthoeken
        XML_labels = []
    
        for key, value in label_items: #[:-1]
            x, y, w, h = value
            XML_labels.append(key)
        
         # Correct rotation of -90° (counterclockwise)in)
            rot_x = y #etiket_height - y
            rot_y = x
            rot_w = h
            rot_h = w
        
         # Rescalinging
            scaled_x = rot_x * scale_x
            scaled_y = rot_y * scale_y
            scaled_w = rot_w * scale_x
            scaled_h = rot_h * scale_y
        
         # Mirror y, because imshow(0,0) is top left is
            final_y = img_height - scaled_y - (img_height - y_end)   # 
            final_x = scaled_x + x_start
    
            center_x = final_x + scaled_h / 2
            center_y = final_y + scaled_w / 2
    
    
            x1,y1,x2,y2,x3,y3,x4,y4 = final_x, final_y, final_x + scaled_h, final_y, final_x + scaled_h, final_y + scaled_w, final_x, final_y + scaled_w 
            points = [(x1,y1),(x2,y2),(x3,y3),(x4,y4)]
            rot_box = []
            for punt in points:
                rot_punt = rotate(midden, punt, hoek)
                rot_box.append(rot_punt)
            #print(f"rotatie_box_label {key} = {rot_box}")
            correcte_rechthoeken.append(rot_box)
    
    
        return correcte_rechthoeken, XML_labels, etiket
    
    def controleren_tekst(tekst_resultaten, tekst_correct):
        check_labels = {}
    
        # Normzeeer tekst_resultaten
        def normaliseer(s):
            return (
                s.replace(".", "")
                 .replace(",", "")
                 .replace(" ", "")
                 .replace("-", "")
                 .replace("_", "")
                 .replace("o", "0")
                 .replace("O", "0")
                 .replace("@", "0")
                 .replace("!", "")
                 .replace(":", "")
                 .replace(";", "")
                 .replace("'", "")
                 .replace("*", "")
                 .replace("i", "1") 
                 .replace("[", "")
                 .replace("]", "")
                 .replace("B", "8")
                 .replace("b", "8")
            )
    
        # Compare normalized strings, but retain readable formatting for XML.
        raw_results = {key: "" if value is None else str(value).strip() for key, value in tekst_resultaten.items()}
        normalized_results = {key: normaliseer(value) for key, value in raw_results.items()}
        raw_expected = ["" if value is None else str(value).strip() for value in tekst_correct]
        normalized_expected = [normaliseer(value) for value in raw_expected]

        def format_ocr_for_xml(value, field_name, expected_value):
            raw_value = "" if value is None else str(value).strip()
            # FIX (v2.2): show a clean value in the result XML for number
            # fields: drop the estimated sign and read a letter o as zero.
            if any(token in str(field_name).casefold() for token in ("weight", "gewicht", "price", "prijs", "date", "datum")):
                raw_value = raw_value.rstrip("℮eE€cC ").replace("o", "0").replace("O", "0")
            digits = normaliseer(raw_value)
            field_name = str(field_name).casefold()
            expected_value = str(expected_value)

            if "date" in field_name and "-" in expected_value:
                date_parts = [len(part) for part in expected_value.split("-")]
                if len(date_parts) > 1 and sum(date_parts) == len(digits) and digits.isdigit():
                    parts = []
                    offset = 0
                    for part_length in date_parts:
                        parts.append(digits[offset:offset + part_length])
                        offset += part_length
                    return "-".join(parts)

            if "weight" in field_name or "gewicht" in field_name:
                default_decimal_places = 3
            elif any(token in field_name for token in ("unit price", "price/kg", "prijs/kg", "emark", "pack price", "price", "prijs")):
                default_decimal_places = 2
            else:
                default_decimal_places = 0

            if default_decimal_places and digits.isdigit():
                if "," in expected_value:
                    decimal_places = sum(
                        character.isdigit()
                        for character in expected_value.split(",", 1)[1]
                    )
                else:
                    # Still preserve the Dutch decimal comma in the OCR result
                    # when the production message omitted its expected value.
                    decimal_places = default_decimal_places
                if decimal_places > 0 and len(digits) > decimal_places:
                    return f"{digits[:-decimal_places]},{digits[-decimal_places:]}"

            return raw_value

        def separator_position_matches(found, expected):
            # Number of digits after the last ',' or '.' must match, if OCR saw one.
            def digits_after_separator(value):
                value = str(value)
                last = max(value.rfind(","), value.rfind("."))
                if last < 0:
                    return None
                return sum(ch.isdigit() for ch in value[last + 1:])
            expected_after = digits_after_separator(expected)
            found_after = digits_after_separator(found)
            if expected_after is None or found_after is None or "-" in str(expected):
                return True
            return expected_after == found_after

        gevonden_tekst = []
        verwacht_tekst = []
        field_names = list(tekst_dict.keys())
        for index, field_name in enumerate(field_names):
            expected_display = raw_expected[index] if index < len(raw_expected) else ""
            raw_value = raw_results.get(index, "")
            found_normalized = normaliseer(raw_value)
            expected_normalized = (
                normalized_expected[index] if index < len(normalized_expected) else ""
            )
            # An expected value must exist and OCR must have returned matching
            # text. Missing input or a missing crop can never compare as pass.
            # FIX (v2): ignore a trailing estimated sign (℮) on the weight and,
            # when OCR did read a decimal separator, require it in the same
            # position as in the expected value (3,99 must not match 39,9).
            found_clean = raw_value.rstrip("℮eE€cC ")
            found_normalized = normaliseer(found_clean)
            check_labels[index] = bool(expected_normalized) and (
                expected_normalized == found_normalized
            ) and separator_position_matches(found_clean, expected_display)
            print(f"{field_name}: expected={expected_normalized!r}, found={found_normalized!r}")
            gevonden_tekst.append(
                format_ocr_for_xml(raw_value, field_name, expected_display)
            )
            verwacht_tekst.append(expected_display)

        return check_labels, gevonden_tekst, verwacht_tekst
    
    
    def find_perspective_coeffs(src_pts, dst_pts):
        """Bereken de perspectief-coëfficiënten voor PIL.transform."""
        """Calculate the perspective coefficients for PIL.transform."""
        print("Calculate the perspective coefficients for PIL.transform.")
        matrix = []
        for p1, p2 in zip(dst_pts, src_pts):
            x, y = p1
            u, v = p2
            matrix.append([x, y, 1, 0, 0, 0, -u*x, -u*y])
            matrix.append([0, 0, 0, x, y, 1, -v*x, -v*y])
        A = np.array(matrix)
        B = np.array(src_pts).flatten()
        res = la.lstsq(A, B, rcond=None)[0]
        return res
    
    def crop_perspective_pillow(frame, src_pts, output_size):
        """
        Crop een geroteerde regio uit een frame met PIL, gegeven 4 bronpunten (polygon).
        :param frame: np.ndarray (BGR of RGB)
        :param src_pts: lijst met 4 (x, y)-tuples in volgorde: [tl, tr, br, bl]
        :param output_size: (breedte, hoogte) van het gewenste resultaat
        :return: PIL Image met het gecropte en getransformeerde beeld
        """
        """
        Crop a rotated region from a frame with PIL, given 4 source points (polygon).
        :param frame: np.ndarray (BGR or RGB)
        :param src_pts: list of 4 (x, y) tuples in order: [tl, tr, br, bl]
        :param output_size: (width, height) of the desired result
        :return: PIL Image with the cropped and transformed image
        """
        image = Image.fromarray(frame)
    
        w, h = output_size
        dst_pts = [(0, 0), (w, 0), (w, h), (0, h)]
    
        coeffs = find_perspective_coeffs(src_pts, dst_pts)
    
        transformed = image.transform(
            output_size,
            Image.PERSPECTIVE,
            coeffs,
            resample=Image.BICUBIC
        )
    
        return transformed
    
    def read_teken_alone(XML_boundingboxes, labels, etiket, frame_np, tekst_correct):
        global read_functie_start
        read_functie_start = timer()
    
        
        tekst_resultaten = {
            0: "Niet gevonden",
            1: "Niet gevonden",
            2: "Niet gevonden",
            3: "Niet gevonden"
        }
    
        global tijd_Easy
        tijd_Easy = 0
    
        label_points = [point for polygon in etiket for point in polygon]
        min_x_etiket = min(point[0] for point in label_points)
        max_x_etiket = max(point[0] for point in label_points)
        min_y_etiket = min(point[1] for point in label_points)
        max_y_etiket = max(point[1] for point in label_points)
        if current_label_box and os.environ.get("BART_POSITION_MODE", "inside_package") == "inside_package":
            # FIX (v2.2): use the detected label box itself. The rotated copy
            # is turned by the estimated angle (incl. a fixed 0.12 rad offset),
            # which makes it look bigger than the real label.
            min_x_etiket, max_x_etiket, min_y_etiket, max_y_etiket = current_label_box
    
        hoekpunten_vak_etiket = None
    
    
        lijst_ocr = []
        lijst_datum = []
        ocr_fields_sent = 0
    
        for bbox, label_echt in zip(XML_boundingboxes, labels):
            hoekpunten = bbox
    
            if label_echt == 0 and os.environ.get("BART_POSITION_MODE", "inside_package") == "inside_package":
                # FIX (v2.2): the old check used fixed ratios (0.9/12, 1.7/9.5,
                # 4.2/12, 6.3/9.5) that fit one tray and one label only, so it
                # failed for this pack even with the label in a normal place.
                # New rule: the whole label must lie on the detected package,
                # with a small tolerance (default 5% of the package size) for
                # box inaccuracy. Set BART_POSITION_MODE=legacy for the old rule.
                tolerance = float(os.environ.get("BART_POSITION_TOLERANCE", "0.05"))
                package_x = [point[0] for point in hoekpunten]
                package_y = [point[1] for point in hoekpunten]
                package_w = max(package_x) - min(package_x)
                package_h = max(package_y) - min(package_y)
                left = min(package_x) - tolerance * package_w
                right = max(package_x) + tolerance * package_w
                top = min(package_y) - tolerance * package_h
                bottom = max(package_y) + tolerance * package_h
                hoekpunten_vak_etiket = [(left, bottom), (right, bottom), (right, top), (left, top)]

            elif label_echt == 0:
                breedte_product = int(np.linalg.norm(np.array(hoekpunten[0]) - np.array(hoekpunten[1])))
                hoogte_product = int(np.linalg.norm(np.array(hoekpunten[0]) - np.array(hoekpunten[3])))
    
                breedte_etiket = 4.2 / 12 * breedte_product
                hoogte_etiket = 6.3 / 9.5 * hoogte_product
                linksboven_x = hoekpunten[0][0] + (0.9 / 12 * breedte_product)
                linksboven_y = hoekpunten[0][1] + (1.7 / 9.5 * hoogte_product)
    
                hoekpunten_vak_etiket = []
                for x, y in [(0, hoogte_etiket), (breedte_etiket, hoogte_etiket), (breedte_etiket, 0), (0, 0)]:
                    hoekpunten_vak_etiket.append((linksboven_x + x, linksboven_y + y))
    
    
            elif label_echt != 0:
                global start_Easy
                start_Easy = timer()
                start_label_Easy = timer()
    
                print(f"{label_echt} is now being processed in the __datum__ code")
    
                x_start, y_start = hoekpunten[0]
                x_end, y_negeer = hoekpunten[1]
                x_negeer, y_end = hoekpunten[3]
    
                # Add enough context around each configured field. The previous
                # fixed 5 px margin clipped the final characters on the date
                # and weight fields in real captures.
                field_width = max(1, int(round(x_end - x_start)))
                field_height = max(1, int(round(y_end - y_start)))
                margin_x = max(10, int(round(field_width * 0.12)))
                margin_left = margin_right = margin_x
                field_name_normalized = str(label_echt).casefold()
                if "weight" in field_name_normalized:
                    # Keep clear of the colored edge mark but include the last digit.
                    margin_left = max(2, int(round(field_width * 0.02)))
                    margin_right = max(24, int(round(field_width * 0.35)))
                if "best before date" in field_name_normalized or "date" in field_name_normalized:
                    # Debug crops showed the final year digit was outside the crop.
                    margin_right = max(24, int(round(field_width * 0.35)))
                if "pack price" in field_name_normalized:
                    # The saved Pack Price crop clips the top of the printed
                    # digits. Extend farther above this field on future captures.
                    margin_top = max(12, int(round(field_height * 0.35)))
                    margin_bottom = max(5, int(round(field_height * 0.15)))
                else:
                    margin_top = margin_bottom = max(5, int(round(field_height * 0.15)))
                if label_echt in detected_field_crops:
                    # FIX (v2.1): a detected box already sits on the printed
                    # value, so use small, equal margins on every side.
                    # v6: 5% at the sides (was 10%): the extra margin caught the
                    # dark tray edge next to a turned label.
                    margin_left = margin_right = max(6, int(round(field_width * 0.05)))
                    if "weight" in field_name_normalized or is_unit_price_field(label_echt):
                        # v8: the weight box also holds the price per kg on the
                        # right; the detected box sometimes ends inside '8,63'.
                        margin_right = max(12, int(round(field_width * 0.15)))
                    margin_top = margin_bottom = max(6, int(round(field_height * 0.20)))
                output_size = (
                    field_width + margin_left + margin_right,
                    field_height + margin_top + margin_bottom,
                )

                hoekpunten2 = [
                    (hoekpunten[0][0] - margin_left, hoekpunten[0][1] - margin_top),
                    (hoekpunten[1][0] + margin_right, hoekpunten[1][1] - margin_top),
                    (hoekpunten[2][0] + margin_right, hoekpunten[2][1] + margin_bottom),
                    (hoekpunten[3][0] - margin_left, hoekpunten[3][1] + margin_bottom)
                ]
    
                # Transforen
                transformed_img = crop_perspective_pillow(frame_np, hoekpunten2, output_size)
                # The price field map includes its small printed heading and
                # excess vertical padding. That makes the value itself occupy
                # too few pixels in the 320x48 recognizer input. Keep a narrow
                # band around the mapped price row (including a safety margin
                # above/below the glyphs) before resizing. This scales with
                # the captured field dimensions and camera distance.
                if label_echt in detected_field_crops and os.environ.get("BART_STRAIGHTEN", "1") == "1":
                    transformed_img, skew_angle = straighten_crop(transformed_img)
                    if skew_angle:
                        print(f"{label_echt}: crop straightened by {skew_angle:.1f} degrees")
                    transformed_img = keep_value_line(transformed_img)
                if "pack price" in field_name_normalized and label_echt not in detected_field_crops:
                    price_band_top = int(round(transformed_img.height * 0.17))
                    price_band_bottom = int(round(transformed_img.height * 0.72))
                    if price_band_bottom - price_band_top >= 12:
                        transformed_img = transformed_img.crop(
                            (0, price_band_top, transformed_img.width, price_band_bottom)
                        )
                #transformed_img = ImageEnhance.Contrast(transformed_img).enhance(2.0)
                #transformed_img = ImageEnhance.Brightness(transformed_img).enhance(1.2)
                #transformed_img = transformed_img.resize((transformed_img.width * 2, transformed_img.height * 2), Image.LANCZOS)
                ##transformed_img = transformed_img.filter(ImageFilter.MedianFilter(size=3))
    
                # Save local-test crops so incorrect reads can be traced to
                # detection geometry or OCR recognition instead of guessed at.
                debug_dir = None
                field_name = "".join(
                    character if character.isalnum() else "_" for character in str(label_echt)
                ).strip("_") or f"field_{ocr_fields_sent + 1}"
                if local_test_mode:
                    debug_dir = Path(save_dir) / "ocr_debug" / f"capture_{genomen_fotos}"
                    try:
                        debug_dir.mkdir(parents=True, exist_ok=True)
                        transformed_img.save(debug_dir / f"{ocr_fields_sent + 1}_{field_name}_crop.png")
                    except OSError as error:
                        print(f"Could not save OCR debug crop: {error}")
                        debug_dir = None

                # OCR both orientations using grayscale, enhanced grayscale, and
                # Otsu thresholding. Save each candidate in local-test mode.
                orientations = [("normal", transformed_img)]
                if not UPRIGHT_ONLY:
                    orientations.append(("rotated180", transformed_img.rotate(180)))
                for orientation, oriented_img in orientations:
                    gray = oriented_img.convert("L")
                    candidates = (
                        ("gray", gray),
                        ("contrast", ImageEnhance.Contrast(gray).enhance(1.6)),
                        ("otsu", otsu_threshold(gray)),
                    )
                    for treatment, candidate_img in candidates:
                        # PaddleOCR recognition expects a fixed-size line image.
                        # Stretching every field crop directly to 320x48 distorts
                        # glyphs (notably short price crops), which can turn a
                        # clear "3,99" into a different number. Fit to the model
                        # canvas while preserving aspect ratio, then pad white.
                        candidate_rgb = candidate_img.convert("RGB")
                        scale = min(
                            rec_model_w / candidate_rgb.width,
                            rec_model_h / candidate_rgb.height,
                        )
                        resized_width = max(1, min(
                            rec_model_w,
                            int(round(candidate_rgb.width * scale)),
                        ))
                        resized_height = max(1, min(
                            rec_model_h,
                            int(round(candidate_rgb.height * scale)),
                        ))
                        resized_candidate = candidate_rgb.resize(
                            (resized_width, resized_height), Image.Resampling.LANCZOS
                        )
                        model_input = Image.new(
                            "RGB", (rec_model_w, rec_model_h), (255, 255, 255)
                        )
                        model_input.paste(resized_candidate, (0, 0))
                        afb = np.asarray(model_input, dtype=np.uint8)
                        if debug_dir is not None:
                            try:
                                candidate_img.save(
                                    debug_dir / f"{ocr_fields_sent + 1}_{field_name}_{orientation}_{treatment}.png"
                                )
                                model_input.save(
                                    debug_dir / f"{ocr_fields_sent + 1}_{field_name}_{orientation}_{treatment}_model_input.png"
                                )
                            except OSError as error:
                                print(f"Could not save OCR debug variant: {error}")

                        cfg = dai.ImageManipConfig()
                        cfg.setFrameType(dai.ImgFrame.Type.BGR888i)
                        cfg.setOutputSize(rec_model_w, rec_model_h)

                        img = dai.ImgFrame()
                        img.setData(afb.tobytes())
                        img.setType(dai.ImgFrame.Type.BGR888i)
                        img.setWidth(rec_model_w)
                        img.setHeight(rec_model_h)
                        image_queue.send(img)
                        config_queue.send(cfg)

                ocr_fields_sent += 1
                
    
                eind_Easy = timer()
                tijd_Easy += eind_Easy - start_Easy
    
        if hoekpunten_vak_etiket is not None:
            #print("etiket vak wordt gecontroleerd")
            global etiket_binnen_grenzen_1
            etiket_binnen_grenzen_1 = controle_etiket_binnen_grenzen(
                hoekpunten_vak_etiket, min_x_etiket, max_x_etiket, min_y_etiket, max_y_etiket
            )
    
        global eind_YOLO
        eind_YOLO = timer()
        return ocr_fields_sent
        
    
    
 # === Connect ======
    def send_files():
        while True:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.connect((HOST, PORT))
                    print(f"Connected to host on {HOST}:{PORT}")
    
                    for filename in os.listdir(IMAGE_FOLDER):
                        if filename.endswith(".png"):
                            filepath = os.path.join(IMAGE_FOLDER, filename)
                            filesize = os.path.getsize(filepath)
    
                            # Header sturen
                            s.sendall(f"{filename}|{filesize}".encode() + b"\n")
    
                            # Wacht op ACK
                            ack = s.recv(2)
                            if ack != b"OK":
                                print("ACK error")
                                continue
    
                            # Bestand sturen
                            with open(filepath, "rb") as f:
                                while chunk := f.read(4096):
                                    s.sendall(chunk)
    
                            print(f"{filename} sent.")
                            os.remove(filepath)  # Verwijder bestand na verzending
    
                    break  # Verlaat na verzenden
    
            except Exception as e:
                print("Error:", e)
                print("Retry in X seconds...")
                time.sleep(0.1)
    
   
    
    def log_text(message: str):
        """Schrijft bericht naar console én naar logbestand."""
        print(message)
        os.makedirs(IMAGE_FOLDER, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(message + "\n")
    
    
    
    def zip_output_folder(folder_path, zip_path):
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for file in os.listdir(folder_path):
                if file.lower().endswith(('.png', '.jpg', '.jpeg', '.txt', '.xml')):
                    full_path = os.path.join(folder_path, file)
                    zipf.write(full_path, arcname=file)
    
    def send_zip_file():
        if not os.path.exists(IMAGE_FOLDER):
            print("No images found to send.")
            return
    
        zip_output_folder(IMAGE_FOLDER, ZIP_PATH)
    
        filesize = os.path.getsize(ZIP_PATH)
        filename = os.path.basename(ZIP_PATH)
    
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                print(f"Connects to host on {HOST}:{PORT}...")
                s.connect((HOST, PORT))
    
                # Send header
                s.sendall(f"{filename}|{filesize}\n".encode())
    
                # Wait for ACK
                ack = s.recv(2)
                if ack != b"OK":
                    print("ACK error received from host.")
                    return
    
                # Send file
                with open(ZIP_PATH, "rb") as f:
                    while chunk := f.read(4096):
                        s.sendall(chunk)
    
                print(f"{filename} successfully sent.")
    
                # Remove only the transmitted archive. Keep source captures in
                # output1 for traceability and review.
                os.remove(ZIP_PATH)
    
        except Exception as e:
            print(f"Error during sending: {e}")
    
        zip_output_folder(IMAGE_FOLDER, ZIP_PATH)
    
        filesize = os.path.getsize(ZIP_PATH)
        filename = os.path.basename(ZIP_PATH)
    
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                print(f"Connects to host on {HOST}:{PORT}...")
                s.connect((HOST, PORT))
    
                # Send header
                s.sendall(f"{filename}|{filesize}\n".encode())
    
                # Wait for ACK
                ack = s.recv(2)
                if ack != b"OK":
                    print("ACK error received from host.")
                    return
    
                # Send file
                with open(ZIP_PATH, "rb") as f:
                    while chunk := f.read(4096):
                        s.sendall(chunk)
    
                print(f"{filename} successfully sent.")
    
                # Remove only the transmitted archive. Keep source captures in
                # output1 for traceability and review.
                os.remove(ZIP_PATH)
    
        except Exception as e:
            print(f"Error during sending: {e}")
    
    def send_zip_file2():
        if not os.path.exists(IMAGE_FOLDER2):
            print("No images found to send.")
            return
    
        zip_output_folder(IMAGE_FOLDER2, ZIP_PATH2)
    
        filesize = os.path.getsize(ZIP_PATH2)
        filename = os.path.basename(ZIP_PATH2)
    
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                print(f"Connects to host on {HOST}:{PORT}...")
                s.connect((HOST, PORT))
    
                # Send header
                s.sendall(f"{filename}|{filesize}\n".encode())
    
                # Wait for ACK
                ack = s.recv(2)
                if ack != b"OK":
                    print("ACK error received from host.")
                    return
    
                # Send file
                with open(ZIP_PATH2, "rb") as f:
                    while chunk := f.read(4096):
                        s.sendall(chunk)
    
                print(f"{filename} successfully sent.")
    
                # Remove only the transmitted archive. Keep source results in
                # output2 for traceability and review.
                os.remove(ZIP_PATH2)
    
        except Exception as e:
            print(f"Error during sending: {e}")
    
        zip_output_folder(IMAGE_FOLDER, ZIP_PATH2)
    
        filesize = os.path.getsize(ZIP_PATH2)
        filename = os.path.basename(ZIP_PATH2)
    
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                print(f"Connects to host on {HOST}:{PORT}...")
                s.connect((HOST, PORT))
    
                # Send header
                s.sendall(f"{filename}|{filesize}\n".encode())
    
                # Wait for ACK
                ack = s.recv(2)
                if ack != b"OK":
                    print("ACK error received from host.")
                    return
    
                # Send file
                with open(ZIP_PATH2, "rb") as f:
                    while chunk := f.read(4096):
                        s.sendall(chunk)
    
                print(f"{filename} successfully sent.")
    
                # Remove only the transmitted archive. Keep source results in
                # output2 for traceability and review.
                os.remove(ZIP_PATH2)
    
        except Exception as e:
            print(f"Error during sending: {e}")
    
    # Create stable local destinations for captures and result XML.
    save_dir = IMAGE_FOLDER
    os.makedirs(save_dir, exist_ok=True)
    save_dir2 = IMAGE_FOLDER2
    os.makedirs(save_dir2, exist_ok=True)
    
    def hoek_vinden_beter(unieke_klassen_obb, unieke_rechthoeken_obb, afb_obb, labels_xml): #A, B should be here
        goede_rotatie = True
        #search for date and label in unieke_klassen
        Roteren = False
        A = next((name for name in labels_xml if "date" in str(name).casefold()), None)
        price_fields = [
            name for name in labels_xml
            if "price" in str(name).casefold()
        ]
        B = next(
            (name for name in price_fields if "unit" not in str(name).casefold()),
            price_fields[-1] if price_fields else None,
        )
        date_class_id = 0
        price_class_id = 3
        if A is None or B is None:
            print("Cannot check label rotation: database label has no date or price field")
            return False, 0.0, 0.0, afb_obb, False

        print(f"Using {A!r} and {B!r} as the rotation reference fields")

        # From parse XML, get a unique key variable containing the two unique keys to calculate rotation.
        
# key variables A, B        
#====Calculate rotation XML data=======
        label_items = list(labels_xml.items())
        #print("label_items: ", label_items)
        XML_labels = []
        XML_values = []
        xml_a = None
        xml_b = None

        for key, value in label_items:
            x, y, w, h = value
            XML_labels.append(key)
        
          # Correct rotation of -90° (counterclockwise)n)
            rot_x = y #etiket_height - y
            rot_y = x
            rot_w = h
            rot_h = w
            XML_values.append([rot_x, rot_y, rot_w, rot_h])
        
        for key, value in zip(XML_labels, XML_values): #x, y, w, h = value
            if key == A: # 0 is Datum
                xml_a = (int(value[0]), int(value[1]))
            elif key == B: # 3 is Prijs
                xml_b = (int(value[0]), int(value[1]))

        if xml_a is None or xml_b is None:
            print("Cannot check label rotation: the XML label is missing the date or price field")
            return False, 0.0, 0.0, afb_obb, False

        x_A, y_A = xml_a
        x_B, y_B = xml_b

        #delta_x = abs(x_A - x_B)
        #delta_y = abs(y_A - y_B)
        delta_x = x_A - x_B
        delta_y = y_B - y_A
        hoek_XML = np.arctan(delta_y/delta_x)

      #====calculate rotation from YOLO detection=======
        date_box = None
        price_box = None
        for index, klas in enumerate(unieke_klassen_obb):
            if klas == date_class_id:
                date_box = unieke_rechthoeken_obb[index]
            elif klas == price_class_id:
                price_box = unieke_rechthoeken_obb[index]

        if date_box is None or price_box is None:
            print("Cannot check label rotation: the camera did not detect both the date and price fields")
            return False, 0.0, 0.0, afb_obb, False

        x4_Datum, y4_Datum = date_box[3]
        x2_Datum, y2_Datum = date_box[1]
        x4_prijs, y4_prijs = price_box[3]
        x2_prijs, y2_prijs = price_box[1]
    
        x_Datum = (x4_Datum + x2_Datum)/2
        y_Datum = (y4_Datum + y2_Datum)/2
        x_prijs = (x4_prijs + x2_prijs)/2
        y_prijs = (y4_prijs + y2_prijs)/2
        delta_x = x_Datum - x_prijs
        delta_y = y_prijs - y_Datum                        
        hoek_detecties = np.arctan(delta_y/delta_x)                  # in radiansen
        
        
        correctie_nummer = 0.12 #

        verschil_hoek = abs(hoek_XML)- abs(hoek_detecties) + correctie_nummer
        rotatie = ((verschil_hoek) * 180 / math.pi)

        if 4 < rotatie < -4:  # NOTE (v2): this test is never true, so every label with
                              # less than 25 degrees rotation goes to the 'else' branch
                              # and gets crops. Kept as-is on purpose: the crop code
                              # below only runs when roteren is True.
            print("✅ Image is rotated properlyd")
            afb_orig = afb_obb
        elif abs(rotatie) > 25:
            print("reject⚠️: label rotated too muchd")
            afb_orig = afb_obb
            goede_rotatie = False
        else:
            Roteren = True

        print("⚠cornerk_XML: ", hoek_XML)
        print("⚠cornerk_det: ", hoek_detecties)
        print("⚠hoekk_verschil: ", verschil_hoek)
        print("⚠️rotatone: ", rotatie)    # The rotation should be used to rotate the frame, but only if the rotation exceeds a certain threshold.
        
# This threshold ensures that the model doesn't rerun for very small rotations.en
        return Roteren, verschil_hoek, rotatie, afb_obb, goede_rotatie
    

    def to_planar(arr: np.ndarray, shape: tuple) -> bytes:
        # shape = (width, height)
        image = Image.fromarray(arr)
        resized = image.resize(shape, resample=Image.BILINEAR)
        resized_np = np.array(resized)
        planar = resized_np.transpose(2, 0, 1)  # (C, H, W)
        return planar.flatten().tobytes()
    
    def concat_strings_if_multiple(strings):
        if len(strings) > 1:
            return ''.join(strings)
        return strings[0] if strings else ''
    
    def zip_output_folder(folder_path, zip_path):
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for file in os.listdir(folder_path):
                if file.lower().endswith(('.png', '.jpg', '.jpeg', '.txt', '.xml')):  # <-- ook txt
                    full_path = os.path.join(folder_path, file)
                    zipf.write(full_path, arcname=file)


    def maak_xml(correct_model, foto_nr, ocr_labels, ocr_resultaten, gevonden_lijst, verwacht_lijst, etiket_rotatie, etiket_in_grens, save_dir, verification_status="VERIFIED", label_lookup=None, ocr_consensus=None):
        print("XML start")
        """
        - foto_nr: nummer of naam van de foto
        - ocr_labels: iterable met labels (kan None zijn als ocr_resultaten een dict is)
        - ocr_resultaten: dict {label: tekst} óf iterable met teksten
        - etiket_rotatie: bool of vergelijkbaar
        - etiket_in_grens: float (0..1 bijvoorbeeld)
        - save_dir: directory waar het XML-bestand moet komen
        """
        #datetime.utcnow().replace(tzinfo=pytz.utc)
        #correctie_tijd = timezone(timedelta(hours=2))
        # Use Windows' configured local time zone; no separate tzdata package is needed.
        now = datetime.now().astimezone()
        ts = now.strftime("%Y-%m-%dT%H:%M:%S")
        filename_ts = now.strftime("%Y-%m-%d_%H-%M-%S")
        print(type(ts), ts)      
        
        #=================================================================================#           
        # Order number and production line required to track identical packages (in XML name)                
        #=================================================================================#
        Ordernummer = "W.I.P"
        productielijn = "W.I.P"

        # foutnummer meegeven{ 0: goed, 1: rotatie fout, .....}
            # Root with attributes instead of tag name on timestamp (tag cannot start with a number)nnen)
        root = ET.Element("Capture", attrib={
            "foto": str(foto_nr),
            "timestamp": ts,
            "goedgekeurd": str(correct_model),
            "verificationStatus": verification_status,
            "Ordernummer": Ordernummer,
            "productielijn": productielijn
        })
        if label_lookup:
            ET.SubElement(root, "LabelLookup", attrib={
                "LabellerField": label_lookup["labeller_field"],
                "LabelName": label_lookup["label_name"],
                "LabelFormatName": label_lookup["format_name"],
                "LabelXMLFile": Path(label_lookup["label_xml_path"]).name,
                "CaptureLookupXML": label_lookup.get("capture_lookup_file", ""),
            })
    
   # Results section with attributes (no spaces in tag names)amen)
        result_attributes = {
            "etiketGoedGedraaid": str(bool(etiket_rotatie)).lower(),
            "etiketBinnenGrenzen": str(bool(etiket_in_grens)).lower()
        }
        if ocr_consensus is not None:
            result_attributes["ocrConsensus"] = str(
                len(ocr_consensus) == len(list(ocr_labels)) and all(ocr_consensus)
            ).lower()
        res = ET.SubElement(root, "Resultaten", attrib=result_attributes)
    
        # OCR-resultaten
        ocr_el = ET.SubElement(res, "OCR")
    
   # Normalize input: either dict, or (labels, values)rden)
        #if isinstance(ocr_resultaten, dict):
        #    items = ocr_resultaten.items()
        #else:
   # expected same lengthengte
        print(type(ocr_labels), type(ocr_resultaten))
        items = zip(list(ocr_labels), list(ocr_resultaten), gevonden_lijst, verwacht_lijst)
    
        for item_index, (lbl, txt, gevonden, verwacht) in enumerate(items):
            item_attributes = {"label": str(lbl)}
            if ocr_consensus is not None and item_index < len(ocr_consensus):
                item_attributes["ocrConsensus"] = str(bool(ocr_consensus[item_index])).lower()
            item = ET.SubElement(ocr_el, "Item", attrib=item_attributes)
            item.text = ('' if txt is None else str(txt))
            res = ET.SubElement(ocr_el, "Item", attrib={
                "resultaten_ocr": f"{'' if gevonden is None else str(gevonden)}",
                "XML_tekst": f"{'' if verwacht is None else str(verwacht)}"
            })

            #res = ET.SubElement(ocr_el, "Item", attrib={"resultaten_ocr": "gevonden", "XML_tekst": "correct"})
            #res.text = f"gevonden = {'' if gevonden is None else str(gevonden)}" + f"correct = {'' if verwacht is None else str(verwacht)}" 

        if label_lookup:
            for field_name in label_lookup.get("not_applicable_fields", []):
                ET.SubElement(
                    ocr_el,
                    "NotApplicable",
                    attrib={"label": str(field_name), "reason": "Not printed for this product"},
                )

        try:
            ET.indent(root, space="  ")
        except AttributeError:
            pass
    
        os.makedirs(save_dir, exist_ok=True)
        xml_path = os.path.join(save_dir, f"{filename_ts}_resultaten_{foto_nr}.xml")
        ET.ElementTree(root).write(xml_path, encoding="utf-8", xml_declaration=True)
        print("XMrunnd")
        return xml_path

    
    
    NN_DIMENSIONS = (640, 640)
    
    labels_xml, etiket_xml, tekst_dict = parse_xml()
    Width, Height, format_hoek = etiket_xml
    
    PG_lijst = []
    for key in tekst_dict.keys():
        PG_lijst.append(str(tekst_dict[key]))
    
    print("OCR field processing order (left-to-right, date last):", list(tekst_dict.keys()))
    print("PG_lijst: ", PG_lijst)
    
    visualizer = dai.RemoteConnection(serveFrontend=True, httpPort=8082) #http://<OAK_IP>:8082/?cid=&t=&streams=Video
    
    tel_foto = 0
    fout_roteren = None

    #device_info = dai.DeviceInfo("172.16.193.81")
    
    #tekst_dict = {}
    etiket_binnen_grenzen_1 = None
    with dai.Pipeline() as pipeline:
        device = pipeline.getDefaultDevice()
        print("Creating pipeline...")
        
        # This can be used if you want to debug your model. You can see the results in the console.
        #device.setLogLevel(dai.LogLevel.DEBUG)
        #device.setLogOutputLevel(dai.LogLevel.DEBUG)
    
        model_description = dai.NNModelDescription(f"model2-{640}x{640}")
        platform = device.getPlatformAsString()
        model_description.platform = platform
    
        nn_archive = dai.NNArchive(archivePath="app/best.rvc4.tar.xz")
        rec_archive = dai.NNArchive(archivePath="app/paddle_ocr.rvc4.tar.xz")
    
    
        cameraNode = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_A)
        cameraNode.setSensorType(dai.CameraSensorType.COLOR)
        cam_q_in = cameraNode.inputControl.createInputQueue()
    
        ctrl = dai.CameraControl()

        # Keep focus and exposure manually controlled for a stable production
        # view, but allow on-site tuning without editing the application.
        camera_focus = int(os.environ.get("BART_CAMERA_FOCUS", "135"))
        camera_exposure_us = int(os.environ.get("BART_CAMERA_EXPOSURE_US", "1600"))
        camera_iso = int(os.environ.get("BART_CAMERA_ISO", "400"))
        if not 0 <= camera_focus <= 255:
            raise ValueError("BART_CAMERA_FOCUS must be between 0 and 255")
        if camera_exposure_us <= 0 or camera_iso <= 0:
            raise ValueError("BART camera exposure and ISO must be positive integers")

        ctrl.setAutoFocusMode(dai.CameraControl.AutoFocusMode.OFF)
        ctrl.setManualFocus(camera_focus)
        ctrl.setManualExposure(camera_exposure_us, camera_iso)
        print(
            f"Camera manual settings: focus={camera_focus}, "
            f"exposure={camera_exposure_us}us, ISO={camera_iso}"
        )
    
        #####ctrl.setManualWhiteBalance(12000)
    
        #ctrl.setHdr(True)
    
        
        imageManip = pipeline.create(dai.node.ImageManip)
        imageManip.initialConfig.setOutputSize(320, 48)
    
        ocr_nn = pipeline.create(ParsingNeuralNetwork).build(
            imageManip.out, rec_archive
        )
    
        #benchmarkIn = pipeline.create(dai.node.BenchmarkIn)
    
        rec_model_w, rec_model_h = rec_archive.getInputSize()
    
        # annotation
        annotation_node = pipeline.create(OCRAnnotationNode)
        
        manip_nn = pipeline.create(dai.node.ImageManip)
        manip_nn.initialConfig.setOutputSize(NN_DIMENSIONS[0], NN_DIMENSIONS[1])
        manip_nn.initialConfig.setFrameType(dai.ImgFrame.Type.BGR888i)
    
   # Important: Increase the maximum frame buffer (1.2 MB should be enough)zijn)
        manip_nn.setMaxOutputFrameSize(1228800)  # 640x640x3 (RGB)
    
        nn = pipeline.create(dai.node.DetectionNetwork).build(
            manip_nn.out,
            nn_archive
        )
        script = pipeline.create(dai.node.Script)
        script.setScript("""
        import time
        import GPIO
        import marshal
        Geel =  26 #20
        bruin =  27 #21
        
        out_pin = GPIO.setup(Geel, GPIO.OUT)
        in_pin = GPIO.setup(bruin, GPIO.IN, GPIO.PULL_DOWN)
        
        toggleVal = False
        inlezen_oud = -1
        while True:
            # Dit zorgt voor toggeling output
            ##toggleVal = not toggleVal
            ##time.sleep(2)
            #node.warn('GPIO toggle: ' + str(toggleVal))
            ##GPIO.write(Geel, toggleVal)
            
            #Dit lees het signaal van de sensor in
            
            inlezen = GPIO.read(bruin)
            
            if inlezen != inlezen_oud:
                if inlezen == 1:
                    node.warn('inlezen: ' + str(inlezen))
                    node.warn('inlezen_oud: ' + str(inlezen_oud))
                    
                    node.warn("Trigger ontvangen op GPIO1, geef bericht dat model mag begingen")
                    b = True
                    payload = marshal.dumps(b)
                    msg = Buffer(1024)
                    msg.setData(payload)
                    node.io['out'].send(msg)
                    time.sleep(0.2)
    
            msg_model = node.io['in'].tryGet()
            if msg_model:
                node.warn("{msg_model}")
                data_model = marshal.loads(msg_model.getData())
                node.warn("{type(data_model)}")
                GPIO.write(Geel, data_model)
                time.sleep(0.05)
                data_model = not data_model
                GPIO.write(Geel, data_model)
            
            inlezen_oud = inlezen
            #node.warn('inlezen_oud: ' + str(inlezen_oud))
            ####time.sleep(5)
    
        """)
        output_script = script.outputs['out'].createOutputQueue()#This is where signal comes frmt
        input_script = script.inputs['in'].createInputQueue()#This is where signal is sent word
        
        # Use the camera's full-resolution image, then crop on-device to reduce USB traffic.
        video = cameraNode.requestOutput((3840, 3000), type=dai.ImgFrame.Type.NV12, fps=2, enableUndistortion=True)
        nn2_queue = nn.out.createOutputQueue()
        
    
        video_manip = pipeline.create(dai.node.ImageManip)
        video_manip.initialConfig.setFrameType(dai.ImgFrame.Type.NV12) #dai.ImgFrame.Type.NV12, dai.ImgFrame.Type.BGR888i
        # Important: Increase the maximum frame buffer (1.2 MB should be enough)
        video_manip.setMaxOutputFrameSize(23520000) #13305708 (2160) # 1080x1080x3 (RGB) #3499200
    
        # Match the centered crop used by collect_data.py; keep BART's existing orientation.
        video_manip.initialConfig.addCrop(896, 288, 2048, 2048)
        video_manip.initialConfig.addRotateDeg(90) # Turn 90 degrees clockwisek mee
        video.link(video_manip.inputImage)
    
        video_output = video_manip.out.createOutputQueue()
        q_size = 3
        video_output.setMaxSize(q_size)
        video_output.setBlocking(False)
    
        #video.link(benchmarkIn.input)
    
        nn_input = manip_nn.inputImage.createInputQueue()
        #config_nn_queue = manip_nn.inputConfig.createInputQueue()
        #video_manip.out.link(manip_nn.inputImage)
    
        image_queue = imageManip.inputImage.createInputQueue(maxSize=32, blocking=True)
        config_queue = imageManip.inputConfig.createInputQueue(maxSize=32, blocking=True)
    
        #ocr_out = annotation_node.text_annotations_output.createOutputQueue()
        resize_out_queue = imageManip.out.createOutputQueue()
        ocr_raw_queue = ocr_nn.out.createOutputQueue(maxSize=32, blocking=True)
    
        ###ref_data = gather_data_node.input_reference.createInputQueue()
    
        #visualizer.addTopic("Video", video_manip.out, "images")
        #visualizer.addTopic("Detecties", nn.out, "images")
    
        teller = 0
        genomen_fotos = 0

    
        print("Pipeline created.")
        pipeline.start()
        cam_q_in.send(ctrl)
        production_message_queue = queue.Queue()
        receiver_thread = start_bart_xml_receiver(production_message_queue)
        #visualizer.registerPipeline(pipeline)
        gelezen_tekst = []
        tijd_rotatie = []
        lijst_fotos = []
        gelezen_scores = []
        expected_ocr_results = 0
        capture_label_lookup = {}
        queue_closed = object()

        def safe_try_get(output_queue, queue_name):
            try:
                return output_queue.tryGet()
            except Exception as error:
                if "MessageQueue was closed" not in str(error):
                    raise
                print(
                    f"Camera pipeline disconnected while reading {queue_name}. "
                    "Capture stopped cleanly; check the OAK USB connection "
                    "and restart BART after the camera is available."
                )
                return queue_closed

        while pipeline.isRunning():
            resized = safe_try_get(resize_out_queue, "camera resize output")
            if resized is queue_closed:
                return
            n = 0
            if resized:
                n += 1
                frame_resized = (resized.getWidth(), resized.getHeight())
                print("[DEBUGResize node produces frame of size:e:", frame_resized)
    
            ocr_raw = safe_try_get(ocr_raw_queue, 'OCR output')
            if ocr_raw is queue_closed:
                return
            if ocr_raw:
                eind_ocr = timer()
                print("scores: ", ocr_raw.scores)
                print("classes: ", ocr_raw.classes)
                text = concat_strings_if_multiple(ocr_raw.classes)
                gelezen_tekst.append(text)
                raw_scores = np.asarray(ocr_raw.scores, dtype=np.float32)
                score = float(raw_scores.mean()) if raw_scores.size else -1.0
                if not text.strip():
                    score = -1.0
                gelezen_scores.append(score)
    
                if expected_ocr_results and len(gelezen_tekst) >= expected_ocr_results:
                    tekst_resultaten = {
                    }
                    aantal_goed = 0 #NOT NEEDED???
                    genomen_foto = lijst_fotos[tel_foto]
                    tel_foto += 1
                    label_lookup = capture_label_lookup.pop(genomen_foto, None)
                    verification_status = (
                        label_lookup.get("verification_status", "INCOMPLETE_LIVE_DATA")
                        if label_lookup else "LAYOUT_ONLY"
                    )
                    # Six predictions per field: three treatments at each
                    # orientation. Require agreement; abstain when they differ.
                    def normalize_candidate(text):
                        # FIX (v2): the weight crop often includes the printed
                        # estimated sign (℮), which OCR returns as 'e', 'c' or '€'
                        # on some photos and not on others. Strip it from the end
                        # so the same label always gives the same value.
                        text = str(text).casefold().strip()
                        text = text.rstrip("℮e€c ")
                        for source, target in (("o", "0"), ("i", "1"), ("l", "1"), ("!", "")):
                            text = text.replace(source, target)
                        return "".join(character for character in text if character.isalnum())

                    ocr_field_count_matches = expected_ocr_results // CANDIDATES_PER_FIELD == len(tekst_dict)
                    if not ocr_field_count_matches:
                        print(
                            f"OCR generated crops for {expected_ocr_results // CANDIDATES_PER_FIELD} of "
                            f"{len(tekst_dict)} configured label fields."
                        )
                    field_consensus = []
                    for field_index in range(expected_ocr_results // CANDIDATES_PER_FIELD):
                        candidate_indexes = range(field_index * CANDIDATES_PER_FIELD, field_index * CANDIDATES_PER_FIELD + CANDIDATES_PER_FIELD)
                        # FIX (v2.3): the detected weight box can also contain the
                        # price per kg ('0,330 8,63' was read as '0,3308,63').
                        # Keep only the part that has the shape of this field.
                        current_field_name = (
                            list(tekst_dict.keys())[field_index]
                            if field_index < len(tekst_dict) else ""
                        )
                        for index in candidate_indexes:
                            gelezen_tekst[index] = extract_field_value(
                                gelezen_tekst[index], current_field_name
                            )
                        groups = {}
                        for index in candidate_indexes:
                            normalized = normalize_candidate(gelezen_tekst[index])
                            if normalized:
                                groups.setdefault(normalized, []).append(index)

                        field_names = list(tekst_dict.keys())
                        field_name = field_names[field_index] if field_index < len(field_names) else str(field_index)
                        expected_value = (
                            str(PG_lijst[field_index]).strip()
                            if field_index < len(PG_lijst)
                            else ""
                        )
                        expected_digits = normalize_candidate(expected_value)

                        # A date must have the same number of digits as its
                        # configured date format (for example, dd-mm-yy = 6).
                        if "date" in field_name.casefold() and expected_digits.isdigit():
                            groups = {
                                value: indexes
                                for value, indexes in groups.items()
                                if value.isdigit() and len(value) == len(expected_digits)
                            }

                        # Each orientation has three preprocessing variants.
                        # Accept agreement within either orientation; requiring
                        # the upside-down image to agree rejected clear upright
                        # readings in recent camera logs.
                        agreement_groups = []
                        field_start = field_index * CANDIDATES_PER_FIELD
                        for indexes in groups.values():
                            for orientation_start in range(0, CANDIDATES_PER_FIELD, 3):
                                # FIX (v2): compare the position INSIDE this field's
                                # six candidates. The old code used the global index,
                                # so only the first field could ever reach consensus.
                                orientation_indexes = [
                                    index for index in indexes
                                    if orientation_start <= index - field_start < orientation_start + 3
                                ]
                                if len(orientation_indexes) >= 2:
                                    agreement_groups.append(orientation_indexes)
                        consensus = max(
                            agreement_groups,
                            key=lambda indexes: (len(indexes), max(gelezen_scores[i] for i in indexes)),
                            default=[],
                        )
                        field_consensus.append(bool(consensus))
                        print(
                            f"OCR candidates for {field_name}: "
                            + ", ".join(
                                f"{('normal' if (index - field_index * CANDIDATES_PER_FIELD) < 3 else 'rotated180')}/"
                                f"{('gray', 'contrast', 'otsu')[index % 3]}="
                                f"{gelezen_tekst[index]!r} ({gelezen_scores[index]:.2f})"
                                for index in candidate_indexes
                            )
                        )
                        available_indexes = [
                            index for index in candidate_indexes
                            if normalize_candidate(gelezen_tekst[index])
                        ]
                        best_available_index = max(
                            available_indexes,
                            key=lambda index: gelezen_scores[index],
                            default=None,
                        )

                        if consensus:
                            best_index = max(consensus, key=lambda index: gelezen_scores[index])
                            tekst_resultaten[field_index] = gelezen_tekst[best_index]
                        elif best_available_index is not None:
                            # Keep the strongest available OCR guess instead of
                            # silently dropping a captured field. The mismatch
                            # check remains false, so this is still unverified.
                            best_index = best_available_index
                            best_text = gelezen_tekst[best_index]
                            best_normalized = normalize_candidate(best_text)
                            if "date" in field_name.casefold() and expected_digits.isdigit():
                                date_candidates = [
                                    index for index in available_indexes
                                    if normalize_candidate(gelezen_tekst[index]).isdigit()
                                    and len(normalize_candidate(gelezen_tekst[index])) == len(expected_digits)
                                ]
                                if date_candidates:
                                    best_index = max(date_candidates, key=lambda index: gelezen_scores[index])
                                    best_text = gelezen_tekst[best_index]
                            elif "price" in field_name.casefold():
                                price_candidates = [
                                    index for index in available_indexes
                                    if normalize_candidate(gelezen_tekst[index]).isdigit()
                                    and len(normalize_candidate(gelezen_tekst[index])) >= 3
                                ]
                                if price_candidates:
                                    best_index = max(price_candidates, key=lambda index: gelezen_scores[index])
                                    best_text = gelezen_tekst[best_index]
                            tekst_resultaten[field_index] = best_text
                            print(
                                f"No OCR consensus for {field_name}; keeping best available "
                                f"candidate ({gelezen_scores[best_index]:.2f}) for review: {best_text!r}"
                            )
                        else:
                            tekst_resultaten[field_index] = ""
                            print(f"OCR returned no text for {field_name}; result is unavailable.")
                    print("tekst_dict", tekst_dict)
                    gelezen_tekst = []
                    gelezen_scores = []
                    expected_ocr_results = 0
                    check_labels, gevonden_lijst, verwacht_lijst = controleren_tekst(tekst_resultaten, PG_lijst)
                    all_ocr_consensus = (
                        len(field_consensus) == len(tekst_dict)
                        and all(field_consensus)
                    )
                    for field_index, has_consensus in enumerate(field_consensus):
                        if not has_consensus:
                            field_name = list(tekst_dict.keys())[field_index]
                            print(
                                f"{field_name}: OCR candidates did not reach consensus."
                            )
                    eind_model = timer()
                    rest_begin = timer()
                    print("time model after activation: ", eind_model - start_abs)
                    #print("tijden checken frames: ", tijd_frames)
                    print('\n') 
                    labels, waardes = tekst_dict.keys(), check_labels.values()

                    correct_model = (
                        len(check_labels) == len(tekst_dict)
                        and ocr_field_count_matches
                        and all(check_labels.values())
                        and all_ocr_consensus
                        and goede_rotatie
                        and etiket_binnen_grenzen_1
                    )
                    if label_lookup and verification_status != "LIVE_DATA":
                        correct_model = False
                        verification_status = "INCOMPLETE_LIVE_DATA"
                        missing_fields = label_lookup.get("missing_expected_fields", [])
                        print(
                            "Final label result: NOT VERIFIED; missing live values for "
                            + (", ".join(missing_fields) if missing_fields else "the production message")
                        )
                    elif label_lookup and correct_model:
                        verification_status = "VERIFIED"
                        print("Final label result: APPROVED; live values, OCR, and position checks passed.")
                    elif label_lookup:
                        verification_status = "VERIFICATION_FAILED"
                        print("Final label result: REJECTED; one or more OCR or position checks failed.")
                    else:
                        # A template or camera-only trigger without the current
                        # production message must never approve a product.
                        correct_model = False
                        verification_status = "LAYOUT_ONLY"
                        print("Final label result: NOT VERIFIED; no production values were attached to this capture.")
                    
                    log_capture_result(
                        genomen_foto, label_lookup, list(tekst_dict.keys()),
                        verwacht_lijst, gevonden_lijst, list(check_labels.values()),
                        field_consensus, goede_rotatie, etiket_binnen_grenzen_1,
                        correct_model, verification_status,
                    )
                    result_dir = save_dir2 if local_test_mode else IMAGE_FOLDER2
                    xml_pad = maak_xml(
                        correct_model, genomen_foto, labels, waardes, gevonden_lijst,
                        verwacht_lijst, goede_rotatie, etiket_binnen_grenzen_1,
                        result_dir, verification_status, label_lookup, field_consensus
                    )
                    print("xml_pad: ", xml_pad)
                    
                    
    
    
                    if local_test_mode:
                        print("Local test mode: keeping results local; ZIP upload skipped")
                    else:
                        zip_output_folder("/output2", "/output2.zip")
                        send_zip_file2()
                    if not correct_model:
                        if local_test_mode:
                            print("Local test mode: reject signal skipped")
                        else:
                            print(
                                "Reject signal sent: the pack could not be verified "
                                f"(verificationStatus={verification_status})."
                            )
                            x = True
                            payload = marshal.dumps(x)
                            msg = dai.Buffer(1024)
                            msg.setData(payload)
                            input_script.send(msg)
                        
                    #else:
                    #    print("stuur signaal naar arduino dat product is goedgekeurd")
                    #    x = True
                    #    payload = marshal.dumps(x)
                    #    msg = dai.Buffer(1024)
                    #    msg.setData(payload)
                    #    input_script.send(msg)
                    
                    rest_eind = timer()
                    print("LOG results time: ", rest_eind - rest_begin)
                    print("time model total: ", rest_eind - start_abs)
                    
            #key = visualizer.waitKey(1)
            #if key == ord("q"):
            #    print("Got q key from the remote connection!")
            #    break
    
            # A physical GPIO signal or an incoming production XML can start capture.
            production_message = None
            msg = safe_try_get(output_script, 'trigger output')
            if msg is queue_closed:
                return
            if msg is not None:
                data = marshal.loads(msg.getData())
            else:
                try:
                    production_message = production_message_queue.get_nowait()
                    data = True
                except queue.Empty:
                    data = False

            if data and production_message is not None:
                try:
                    fields = production_message["fields"]
                    labeller_field, label_name = select_bart_label_reference(fields)
                    format_xml = get_label_xml(label_name)
                    format_root = ET.fromstring(format_xml)
                    if format_root.tag.split("}")[-1].lower() != "format" or format_root.find("items") is None:
                        raise ValueError("The database result is not a BART label format XML")
                    selected_labels, selected_etiket, selected_text = parse_xml(format_xml)
                    if len(selected_etiket) != 3 or not selected_text:
                        raise ValueError("The database label is missing dimensions or text fields")
                    not_applicable_fields = non_applicable_label_fields(
                        fields, selected_text.keys()
                    )
                    not_applicable_keys = {
                        "".join(character for character in name.casefold() if character.isalnum())
                        for name in not_applicable_fields
                    }
                    # Keep the database layout as the geometry source, but skip
                    # fields this product's message says are not applicable.
                    # Unit Price is skipped when its optional attribute is absent.
                    selected_labels = {
                        name: box for name, box in selected_labels.items()
                        if "".join(character for character in name.casefold() if character.isalnum())
                        not in not_applicable_keys
                    }
                    selected_text = {
                        name: value for name, value in selected_text.items()
                        if "".join(character for character in name.casefold() if character.isalnum())
                        not in not_applicable_keys
                    }
                    if not selected_text:
                        raise ValueError("No OCR fields remain after applying OCR_Not_Applicable")
                    format_name = next(
                        (prop.get("value", "") for prop in format_root.findall("property")
                         if prop.get("name") == "LabelName"),
                        "",
                    )
                    label_xml_path = save_label_xml(label_name, format_xml)
                    labels_xml = selected_labels
                    etiket_xml = selected_etiket
                    live_values, missing_fields = production_expected_values(
                        fields, selected_text.keys()
                    )
                    tekst_dict = {
                        field_name: live_values.get(field_name, "")
                        for field_name in selected_text
                    }
                    Width, Height, format_hoek = etiket_xml
                    PG_lijst = [str(tekst_dict[key]) for key in tekst_dict]
                    live_status = "LIVE_DATA" if not missing_fields else "INCOMPLETE_LIVE_DATA"
                    production_message["label_lookup"] = {
                        "labeller_field": labeller_field,
                        "label_name": label_name,
                        "format_name": format_name or "unknown",
                        "label_xml_path": str(label_xml_path),
                        "format_xml": format_xml,
                        "verification_status": live_status,
                        "missing_expected_fields": missing_fields,
                        "not_applicable_fields": not_applicable_fields,
                    }
                    print(
                        f"Received product {fields.get('Plu_Number', 'unknown')}; "
                        f"database label {labeller_field}={label_name} resolved to format "
                        f"{format_name or 'unknown'}"
                    )
                    print(f"Using database label format {format_name or 'unknown'} for this capture.")
                    print(f"Saved database label XML: {label_xml_path}")
                    print("Live OCR expected values:", tekst_dict)
                    if not_applicable_fields:
                        print(
                            "OCR field(s) not applicable for this product: "
                            + ", ".join(not_applicable_fields)
                        )
                    if missing_fields:
                        print(
                            "Incoming production message is missing expected OCR field(s): "
                            + ", ".join(missing_fields)
                            + ". These fields will not be compared against template placeholders."
                        )
                    else:
                        print("All configured OCR fields mapped to live production values.")
                except Exception as error:
                    print(f"Database label lookup failed; capture skipped: {error}")
                    data = False

            if data:
                if production_message is not None:
                    fields = production_message["fields"]
                    print(
                        "XML trigger received; capturing for "
                        f"PLU {fields.get('Plu_Number', 'unknown')} / "
                        f"label {production_message.get('label_lookup', {}).get('label_name', fields.get('Labeller1', 'unknown'))}"
                    )
                else:
                    print("signaal ontvangen, frame word bepaald")
                start_abs = timer()
                
                aantal_goed = 0
                try:
                    # FIX (v2): the queue keeps up to 3 old frames (at 2 fps that is
                    # up to 1.5 s old). Throw those away and wait for frames taken
                    # AFTER the trigger, so the photo always shows the current pack.
                    # Set BART_FRESH_FRAMES=0 to use the original getAll() behaviour.
                    if os.environ.get("BART_FRESH_FRAMES", "1") == "1":
                        video_output.tryGetAll()
                        frames_per_trigger = int(os.environ.get("BART_FRAMES_PER_TRIGGER", "2"))
                        frames = [video_output.get() for _ in range(max(1, frames_per_trigger))]
                    else:
                        frames = video_output.getAll()
                except Exception as error:
                    if "MessageQueue was closed" not in str(error):
                        raise
                    print(
                        "Camera pipeline disconnected while reading frames. "
                        "The capture is being stopped cleanly; check the OAK "
                        "USB connection and restart BART after the camera is available."
                    )
                    return
                tijd_lijst = []
                best_label_frame = None
                best_label_score = -1.0
                # Check frames until the first suitable package is found.
                for frame in frames:
                    tijd_beging = timer()
                    teller += 1
                    frame_color = frame.getCvFrame()
                    # Keep the full-size frame for the saved photo, but send
                    # only the detector's 640x640 input back over USB.
                    detection_image = Image.fromarray(frame_color).resize(
                        NN_DIMENSIONS, Image.Resampling.BILINEAR
                    )
                    detection_frame = dai.ImgFrame()
                    detection_frame.setType(dai.ImgFrame.Type.BGR888i)
                    detection_frame.setWidth(NN_DIMENSIONS[0])
                    detection_frame.setHeight(NN_DIMENSIONS[1])
                    detection_frame.setData(np.asarray(detection_image, dtype=np.uint8))
                    detection_transform = frame.getTransformation()
                    detection_transform.addScale(
                        NN_DIMENSIONS[0] / frame.getWidth(),
                        NN_DIMENSIONS[1] / frame.getHeight(),
                    )
                    detection_transform.setSize(
                        NN_DIMENSIONS[0], NN_DIMENSIONS[1]
                    )
                    detection_frame.setTransformation(detection_transform)
                    nn_input.send(detection_frame)
                    try:
                        pack = nn2_queue.get()
                    except Exception as error:
                        if "MessageQueue was closed" not in str(error):
                            raise
                        print(
                            "Camera pipeline disconnected while waiting for "
                            "neural-network results. The capture is being stopped "
                            "cleanly; check the OAK USB connection and restart "
                            "BART after the camera is available."
                        )
                        return
                    packet = pack.detections

                    label_lijst = [d.label for d in packet]
                    locatie_lijst = [[d.xmin, d.xmax, d.ymin, d.ymax] for d in packet]
                    confid_lijst = [d.confidence for d in packet]

                    # Keep the best frame that has the label plus the date and
                    # price detections, even if the whole package is not visible.
                    required_label_fields = (0, 1, 3)
                    if all(class_id in label_lijst for class_id in required_label_fields):
                        field_confidences = [
                            max(
                                confidence
                                for detected_class, confidence in zip(label_lijst, confid_lijst)
                                if detected_class == class_id
                            )
                            for class_id in required_label_fields
                        ]
                        fallback_score = min(field_confidences)
                        if fallback_score > best_label_score:
                            best_label_score = fallback_score
                            best_label_frame = (
                                frame_color.copy(),
                                label_lijst,
                                locatie_lijst,
                                confid_lijst,
                            )

                    box_gesorteerd = [hoeken_box_sorteren(box) for box in locatie_lijst]
                    unieke_klassen_obb, unieke_config_obb, unieke_rechthoeken_obb = filter_lijst_obb(
                        label_lijst, confid_lijst, box_gesorteerd
                    )

                    afstand_lijst = np.array([
                        [box[1][0] - box[0][0], box[3][1] - box[0][1]]
                        for box in unieke_rechthoeken_obb
                    ])
                    grootte_paketje = []
                    conf_pakje = []
                    for idx, label in enumerate(unieke_klassen_obb):
                        if label == 4:
                            conf_pakje.append(unieke_config_obb[idx])
                            grootte_paketje.append(afstand_lijst[idx])

                    tijd_eind = timer()
                    tijd_lijst.append(round(tijd_eind, 4))

                    if not grootte_paketje:
                        print(" ⚠️ This frame does not meet the requirements.")
                        print("frame does not contain product")
                        continue

                    if not (
                        grootte_paketje[0][0] >= 0.8
                        and grootte_paketje[0][1] >= 0.4
                        and conf_pakje[0] >= 0.7
                    ):
                        # Keep checking the remaining frames. If none shows the
                        # full package, use the best label-readable frame below.
                        continue

                    print("Er is een geschikte frame gevonden")
                    genomen_fotos += 1
                    lijst_fotos.append(genomen_fotos)
                    aantal_goed = 1
                    break

                # If no full-package frame passed, still try the best frame
                # where BART found the label, date, and price.
                if aantal_goed == 0 and best_label_frame is not None:
                    frame_color, label_lijst, locatie_lijst, confid_lijst = best_label_frame
                    genomen_fotos += 1
                    lijst_fotos.append(genomen_fotos)
                    aantal_goed = 1
                    etiket_binnen_grenzen_1 = False
                    print(
                        "⚠️ No complete-package frame found; "
                        "trying label reading on the best available frame."
                    )

                #Start hier
                if aantal_goed == 0:
                    print(
                        "No frame showed the label, date, and price clearly enough "
                        "for BART to attempt OCR."
                    )
                else:
                    # Keep one current capture set: the JPEG plus the message
                    # and label-lookup XML that explain that same picture.
                    for old_capture_file in Path(save_dir).glob("captured_foto_*"):
                        if old_capture_file.is_file():
                            old_capture_file.unlink()
                    # Keep only the newest OCR debug crops and result files.
                    debug_root = Path(save_dir) / "ocr_debug"
                    if debug_root.exists():
                        for old_debug_item in debug_root.iterdir():
                            if old_debug_item.is_dir():
                                shutil.rmtree(old_debug_item)
                            else:
                                old_debug_item.unlink()
                    results_root = Path(save_dir2)
                    for old_result_item in results_root.iterdir():
                        if old_result_item.is_dir():
                            shutil.rmtree(old_result_item)
                        else:
                            old_result_item.unlink()
                    print("Cleared previous OCR debug and output2 files for the new capture.")

                    im = Image.fromarray(frame_color)
                    b, g, r = im.split()
                    im = Image.merge("RGB", (r, g, b))
                    photo_path = os.path.join(save_dir, f"captured_foto_{genomen_fotos}.jpg")
                    im.save(photo_path, quality=95, subsampling=0)  # Preserve label detail for image review.
                    if production_message is not None:
                        message_path = os.path.join(save_dir, f"captured_foto_{genomen_fotos}.xml")
                        Path(message_path).write_text(production_message["xml"], encoding="utf-8")
                        label_lookup = production_message.get("label_lookup")
                        if label_lookup:
                            capture_label_lookup[genomen_fotos] = label_lookup
                            lookup_path = save_capture_label_lookup(
                                save_dir, genomen_fotos, production_message["xml"], label_lookup
                            )
                            label_lookup["capture_lookup_file"] = Path(lookup_path).name
                            print(f"Saved database label lookup XML: {lookup_path}")
                        print(f"Saved image and its XML message: {photo_path}")
                    print("📸 photo taken")
        
                    if local_test_mode:
                        print("Local test mode: image and message kept local; ZIP upload skipped")
                    else:
                        threading.Thread(target=send_zip_file, daemon=True).start() #Ensures that pipelines are less likely to get stuck.oopt.
                    try:
                        hoogte_afb = frame_color.shape[0]
                        breedte_afb = frame_color.shape[1]
                        afb_obb_1 = frame_color
        
                        box_gesorteerd = [hoeken_box_sorteren(box) for box in locatie_lijst]
                        box_gesorteerd = np.array(box_gesorteerd)
        
                        box_locatie = []
                        for labels in box_gesorteerd:
                            label_locatie = [[int(x * breedte_afb), int(y * hoogte_afb)] for (x, y) in labels]
                            box_locatie.append(label_locatie)
                        
        
                        unieke_klassen_obb, unieke_config_obb, unieke_rechthoeken_obb = filter_lijst_obb(label_lijst, confid_lijst, box_locatie)

                        roteren, hoek, rotatie, afb_obb_1, goede_rotatie = hoek_vinden_beter(unieke_klassen_obb, unieke_rechthoeken_obb, afb_obb_1, labels_xml)
                        # Build the label crops even when rotation cannot be verified.
                        XML_rechthoeken = []
                        XML_labels = []
                        etiket_punten = []
                        etiket_afb = None
                        rechthoeken = []
        
                        if roteren or not goede_rotatie:
                            index = -1
                            for box, labels in zip(unieke_rechthoeken_obb, unieke_klassen_obb):
                                index += 1
                                if int(labels) == 1:
                                    #H = box[3][1] - box[0][1]
                                    H = box[2][1] - box[1][1]
                                    W = box[1][0] - box[0][0]
                                    # L = (Sin(x)+Cos(x))*I.
                                    # H en W zijn allebij (L) in de formule
        
                                    H_echt = H/(math.sin(abs(hoek))+math.cos(abs(hoek)))
                                    W_echt = W/(math.sin(abs(hoek))+math.cos(abs(hoek)))
                                
                                    #This is what is calculated too much at the current coordinatesnaten
                                    W_aftrek = int((W - W_echt)/1.5)
                                    H_aftrek = int((H - H_echt)/4)
                                    
                                    #correct the points
                                    unieke_rechthoeken_obb[index][0] = (unieke_rechthoeken_obb[index][0][0] + W_aftrek, unieke_rechthoeken_obb[index][0][1] + H_aftrek)
                                    unieke_rechthoeken_obb[index][1] = (unieke_rechthoeken_obb[index][1][0] - W_aftrek, unieke_rechthoeken_obb[index][1][1] + H_aftrek)
                                    unieke_rechthoeken_obb[index][2] = (unieke_rechthoeken_obb[index][2][0] - W_aftrek, unieke_rechthoeken_obb[index][2][1] - H_aftrek)
                                    unieke_rechthoeken_obb[index][3] = (unieke_rechthoeken_obb[index][3][0] + W_aftrek, unieke_rechthoeken_obb[index][3][1] - H_aftrek)
            
                            rechthoeken = []
                            for box, labels in zip(range(len(unieke_rechthoeken_obb)), unieke_klassen_obb):
                                if int(labels) != 4:
                                    x1, y1 = unieke_rechthoeken_obb[box][0]
                                    x2, y2 = unieke_rechthoeken_obb[box][2]
                                    midden = (x1 + (x2 - x1) / 2, y1 + (y2 - y1) / 2)
                                    rot_box = []
                                    for punt in unieke_rechthoeken_obb[box]:
                                        rot_punt = rotate(midden, punt, hoek)
                                        rot_box.append(rot_punt)
                                    rechthoeken.append(rot_box)
                                else:
                                    rechthoeken.append(unieke_rechthoeken_obb[box])
        
                            for bbox, labels in zip(unieke_rechthoeken_obb, unieke_klassen_obb):
                                #print(f"label{labels} bbox{bbox}")
                                if int(labels) == 1:
                                    #print("bbox etiket", bbox) #splits de punten op in x- en y-lijsten
                                    x_vals, y_vals = zip(*bbox)
                                    
                                    min_x = min(x_vals)
                                    max_x = max(x_vals)
                                    min_y = min(y_vals)
                                    max_y = max(y_vals)
                                    
                                    #print(f"min_x: {min_x}, max_x: {max_x}")
                                    #print(f"min_y: {min_y}, max_y: {max_y}")
                                    etiket_afb = [min_y,max_y,min_x,max_x]
                                    
                            # If the label detector missed its separate box, estimate
                            # the label area from the detected package box. This lets
                            # BART attempt the configured OCR crops, while rotation
                            # and result verification remain false for this fallback.
                            if etiket_afb is None:
                                package_box = next(
                                    (
                                        bbox for bbox, detected_class in zip(
                                            unieke_rechthoeken_obb, unieke_klassen_obb
                                        )
                                        if int(detected_class) == 4
                                    ),
                                    None,
                                )
                                if package_box is not None:
                                    package_width = float(
                                        np.linalg.norm(
                                            np.asarray(package_box[0]) - np.asarray(package_box[1])
                                        )
                                    )
                                    package_height = float(
                                        np.linalg.norm(
                                            np.asarray(package_box[0]) - np.asarray(package_box[3])
                                        )
                                    )
                                    label_left = package_box[0][0] + (0.9 / 12 * package_width)
                                    label_top = package_box[0][1] + (1.7 / 9.5 * package_height)
                                    label_width = 4.2 / 12 * package_width
                                    label_height = 6.3 / 9.5 * package_height
                                    x_start = max(0, int(round(label_left)))
                                    y_start = max(0, int(round(label_top)))
                                    x_end = min(
                                        breedte_afb,
                                        int(round(label_left + label_width)),
                                    )
                                    y_end = min(
                                        hoogte_afb,
                                        int(round(label_top + label_height)),
                                    )
                                    if x_end > x_start and y_end > y_start:
                                        etiket_afb = [y_start, y_end, x_start, x_end]
                                        print(
                                            "Label detector missed the label box; "
                                            "estimating its region from the package box. "
                                            "OCR will remain unverified."
                                        )

                            # Build template field crops from the detected or estimated label region.
                            current_label_box.clear()
                            if etiket_afb is not None:
                                current_label_box.extend(
                                    [float(etiket_afb[2]), float(etiket_afb[3]), float(etiket_afb[0]), float(etiket_afb[1])]
                                )
                                XML_rechthoeken, XML_labels, etiket_punten = xml_box(
                                    format_hoek, etiket_afb, labels_xml, Width, Height,
                                    hoek, rotatie, afb_obb_1
                                )
                                # FIX (v2.1): the calculated template position moves
                                # with small changes in the label box, which cut off
                                # digits (e.g. weight read as '.0,40'). When YOLO
                                # detected the field itself, crop that box instead.
                                detected_field_crops.clear()
                                if os.environ.get("BART_CROP_FROM_DETECTION", "1") == "1":
                                    for field_position, field_name in enumerate(XML_labels):
                                        class_id = detection_class_for_field(field_name)
                                        if class_id is None and is_unit_price_field(field_name):
                                            # FIX (v5): the model has no class for the price
                                            # per kg. Its calculated crop caught a mark at
                                            # the edge ('8,631', '8,63F'), while the detected
                                            # weight box shows '0,330 8,63' cleanly. Use the
                                            # weight box; extract_field_value() keeps 8,63.
                                            class_id = 2
                                        if class_id is None:
                                            continue
                                        detected_box = next(
                                            (
                                                box for box, detected_class in zip(
                                                    unieke_rechthoeken_obb, unieke_klassen_obb
                                                )
                                                if int(detected_class) == class_id
                                            ),
                                            None,
                                        )
                                        if detected_box is not None:
                                            XML_rechthoeken[field_position] = [
                                                (float(point[0]), float(point[1])) for point in detected_box
                                            ]
                                            detected_field_crops.add(field_name)
                                    print(
                                        "OCR crop source: detected box for "
                                        + (", ".join(sorted(detected_field_crops)) or "no fields")
                                        + "; template position for the rest."
                                    )
                                # Preserve the existing package-boundary check when available.
                                for bbox, labels in zip(rechthoeken, unieke_klassen_obb):
                                    if int(labels) == 4:
                                        XML_rechthoeken.append(bbox)
                                        XML_labels.append(0)
                            else:
                                print("No label-region box detected; cannot map database fields for OCR.")
                            eind_berekening = timer()
                        if etiket_punten:
                            ocr_fields_sent = read_teken_alone(
                                XML_rechthoeken, XML_labels, etiket_punten, afb_obb_1, tekst_dict
                            )
                        else:
                            ocr_fields_sent = 0
                        expected_ocr_results = ocr_fields_sent * CANDIDATES_PER_FIELD
                        if not ocr_fields_sent:
                            print("No label text crops were created for OCR.")
                            # Still write a complete, explicit failed result for
                            # this photo instead of leaving output2 empty.
                            label_lookup = capture_label_lookup.pop(genomen_fotos, None)
                            result_status = "LAYOUT_ONLY"
                            if label_lookup:
                                result_status = (
                                    "VERIFICATION_FAILED"
                                    if label_lookup.get("verification_status") == "LIVE_DATA"
                                    else "INCOMPLETE_LIVE_DATA"
                                )
                            field_names = list(tekst_dict.keys())
                            result_path = maak_xml(
                                False,
                                genomen_fotos,
                                field_names,
                                [False] * len(field_names),
                                [""] * len(field_names),
                                [str(tekst_dict.get(name, "")) for name in field_names],
                                goede_rotatie,
                                etiket_binnen_grenzen_1,
                                save_dir2 if local_test_mode else IMAGE_FOLDER2,
                                result_status,
                                label_lookup,
                            )
                            print("Saved failed verification result:", result_path)
                            if local_test_mode:
                                print("Local test mode: result kept local; reject signal skipped")
                            else:
                                zip_output_folder("/output2", "/output2.zip")
                                send_zip_file2()
                                print("Reject signal sent: OCR produced no label-field crops.")
                                reject_payload = marshal.dumps(True)
                                reject_buffer = dai.Buffer(1024)
                                reject_buffer.setData(reject_payload)
                                input_script.send(reject_buffer)
                        else:
                            print("OCR label-field crops queued for comparison.")
                            
                    except Exception as e:
                        print(f"⚠️ Error processing NN results: {e}")
                        verwerking_model_goed = False

if __name__ == "__main__":
    main()
