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
from collections import deque
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter
from depthai_nodes.node import ParsingNeuralNetwork
import xml.etree.ElementTree as ET
import threading
from zoneinfo import ZoneInfo

print("depthai version: ", dai.__version__)
def main():
    XML_map = "XML_map/XML_data.xml"

    global rec_model_w, rec_model_h, start_abs, eind_abs, tekst_dict, start, eind_berekening
    global start_signaal, eind_signaal, start_verw_nn, eind_verw_nn, start_XML_bereken, eind_XML_bereken
    global tel_foto, verwerking_model_goed
    global frame_color, teller, aantal_goed
    
    
    global HOST, PORT, THRESH_HIGH, THRESH_LOW, MIN_DETECTIONS, COOLDOWN_SEC, STABLE_FRAMES
    global last_capture, history, armed, IMAGE_FOLDER, ZIP_PATH, IMAGE_FOLDER2, ZIP_PATH2
    ##### configuraties model #################
    HOST = '10.31.79.12'     # <-- IP of your HOST computer
    PORT = 9999
    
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
    
     # === Config ===
    IMAGE_FOLDER = "/output"
    ZIP_PATH = "/output.zip"
    
    IMAGE_FOLDER2 = "/output2"
    ZIP_PATH2 = "/output2.zip"
    
    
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
    
        if min_x > grens_links and max_x <grens_rechts:
            binnen_x = True
        else:
            binnen_x = False
        if min_y > grens_boven and max_y <grens_onder:
            binnen_y = True
        else:
            binnen_y = False
    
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
        
    
    def parse_xml():
     # Read XML filezen
        tree = ET.parse(XML_map) # Replace 'file.xml' with the name of your XML fileand
        root = tree.getroot()
        
        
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
    
     # Apply normalization to dictionary valuesden
        tekst_resultaten = {k: normaliseer(v) for k, v in tekst_resultaten.items()}
    
     #!!!!!!!!!!!! can be used if you want to compare real valuesken
        tekst_correct = ['24-07-25', '0,330', '8,63', '2,85']
        #tekst_correct = ['24-07-25', '0,130', '8,66', '2,85']
        #tekst_correct = ['99-99-99', '9,999', '9,99', '9,99']
        
        # Normzeeer tekst_correct
        tekst_correct = [normaliseer(v) for v in tekst_correct]
    
        gevonden_tekst = []
        verwacht_tekst = []
        
     # Combine all values from the dictionary into one stringing
        index = 0
        try:
            for key in tekst_resultaten.keys():
                print(f"correct-found: {tekst_correct[index]}, {tekst_resultaten[key]}")
                check_labels[index] = str(tekst_correct[index]) == str(tekst_resultaten[key])
                gevonden_tekst.append(str(tekst_resultaten[key]))
                verwacht_tekst.append(str(tekst_correct[index]))
                index += 1
                print("check_labels: ", check_labels)
        except Exception as e:
            print(f"⚠️ Number of text boxes found does not match the number of text boxes indicated, error: {e}")
            verwerking_model_goed = False
    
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
    
        vals1, vals2, vals3, vals4 = zip(*etiket)
        min_x_etiket = vals1[0][0]
        max_x_etiket = vals3[0][0]
        min_y_etiket = vals1[0][1]
        max_y_etiket = vals3[0][1]
    
        hoekpunten_vak_etiket = None
    
    
        lijst_ocr = []
        lijst_datum = []
    
        for bbox, label_echt in zip(XML_boundingboxes, labels):
            hoekpunten = bbox
    
            if label_echt == 0:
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
    
                output_size = (x_end - x_start, y_end - y_start)
                #print("output_size check: ", output_size)
    
                hoekpunten2 = [
                    (hoekpunten[0][0] - 5, hoekpunten[0][1] - 5),
                    (hoekpunten[1][0] + 5, hoekpunten[1][1] - 5),
                    (hoekpunten[2][0] + 5, hoekpunten[2][1] + 5),
                    (hoekpunten[3][0] - 5, hoekpunten[3][1] + 5)
                ]
    
                # Transforen
                transformed_img = crop_perspective_pillow(frame_np, hoekpunten2, output_size)
                #transformed_img = ImageEnhance.Contrast(transformed_img).enhance(2.0)
                #transformed_img = ImageEnhance.Brightness(transformed_img).enhance(1.2)
                #transformed_img = transformed_img.resize((transformed_img.width * 2, transformed_img.height * 2), Image.LANCZOS)
                ##transformed_img = transformed_img.filter(ImageFilter.MedianFilter(size=3))
    
                gray = transformed_img.convert('L')
                bw = otsu_threshold(gray).convert("RGB")
                #threshold = 150
                #bw = gray.point(lambda p: 255 if p > threshold else 0).convert('RGB')
                #bw.save(f"{save_dir2}/{teller}_label_{label_echt}.jpg", quality=85)  # JPEG is veel sneller én kleiner
    
                afb = np.array(bw)
                
                ###plt.imsave(f"{save_dir}/label_{label_echt}.png", img2)
    
                cfg = dai.ImageManipConfig()
                cfg.setFrameType(dai.ImgFrame.Type.BGR888i)
                cfg.setOutputSize(rec_model_w, rec_model_h)
    
                img = dai.ImgFrame()
                img.setData(afb.tobytes())
                img.setType(dai.ImgFrame.Type.BGR888i)
                img.setWidth(afb.shape[1])
                img.setHeight(afb.shape[0])
                #img.setTimestamp(datetime.timedelta(seconds=0))
                #img.setSequenceNum(label_echt)
    
                
                image_queue.send(img)
                config_queue.send(cfg)
                
    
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
    
                # Cleaning up
                os.remove(ZIP_PATH)
                for f in os.listdir(IMAGE_FOLDER):
                    if f.lower().endswith(('.png', '.jpg', '.jpeg', '.txt', '.xml')):
                        os.remove(os.path.join(IMAGE_FOLDER, f))
    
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
    
                # Cleaning up
                os.remove(ZIP_PATH)
                for f in os.listdir(IMAGE_FOLDER):
                    if f.lower().endswith(('.png', '.jpg', '.jpeg', '.txt', '.xml')):
                        os.remove(os.path.join(IMAGE_FOLDER, f))
    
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
    
                # Cleaning up
                os.remove(ZIP_PATH2)
                for f in os.listdir(IMAGE_FOLDER2):
                    if f.lower().endswith(('.png', '.jpg', '.jpeg', '.txt', '.xml')):
                        os.remove(os.path.join(IMAGE_FOLDER2, f))
    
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
    
                # Cleaning up
                os.remove(ZIP_PATH2)
                for f in os.listdir(IMAGE_FOLDER2):
                    if f.lower().endswith(('.png', '.jpg', '.jpeg', '.txt', '.xml')):
                        os.remove(os.path.join(IMAGE_FOLDER2, f))
    
        except Exception as e:
            print(f"Error during sending: {e}")
    
    # Creates a directory in the camera where the images will go
    save_dir="output"
    os.makedirs(save_dir, exist_ok=True)
    save_dir2="output2"
    os.makedirs(save_dir2, exist_ok=True)
    
    def hoek_vinden_beter(unieke_klassen_obb, unieke_rechthoeken_obb, afb_obb, labels_xml): #A, B should be here
        goede_rotatie = True
        #search for date and label in unieke_klassen
        xml = ["Best Before Date", "Weight", "Unit Price",  "Price"]
        Roteren = False
        A, B = "Best Before Date", "Price"

        print("index A, B: ", xml.index(A), xml.index(B))

        # From parse XML, get a unique key variable containing the two unique keys to calculate rotation.
        
# key variables A, B        
#====Calculate rotation XML data=======
        label_items = list(labels_xml.items())
        #print("label_items: ", label_items)
        XML_labels = []
        XML_values = []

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
                x_A, y_A = int(value[0]), int(value[1])
            elif key == B: # 3 is Prijs
                x_B, y_B = int(value[0]), int(value[1]) 

        #delta_x = abs(x_A - x_B)
        #delta_y = abs(y_A - y_B)
        delta_x = x_A - x_B
        delta_y = y_B - y_A
        hoek_XML = np.arctan(delta_y/delta_x)

      #====calculate rotation from YOLO detection=======
        index = 0
        for klas in unieke_klassen_obb:
            if klas == xml.index(A): # 0 is Dat/Dateum
                x4_Datum, y4_Datum = unieke_rechthoeken_obb[index][3]
                x2_Datum, y2_Datum = unieke_rechthoeken_obb[index][1]
            elif klas == xml.index(B): # 3 is Pri/Pricejs
                x4_prijs, y4_prijs = unieke_rechthoeken_obb[index][3]
                x2_prijs, y2_prijs = unieke_rechthoeken_obb[index][1]
            index += 1
    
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

        if 4 < rotatie < -4:  #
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


    def maak_xml(correct_model, foto_nr, ocr_labels, ocr_resultaten, gevonden_lijst, verwacht_lijst, etiket_rotatie, etiket_in_grens, save_dir):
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
        ts = datetime.now(ZoneInfo("Europe/Amsterdam")).strftime("%Y-%m-%dT%H:%M:%S")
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
            "Ordernummer": Ordernummer,
            "productielijn": productielijn
        })
    
   # Results section with attributes (no spaces in tag names)amen)
        res = ET.SubElement(root, "Resultaten", attrib={
            "etiketGoedGedraaid": str(bool(etiket_rotatie)).lower(),
            "etiketBinnenGrenzen": str(bool(etiket_in_grens)).lower() 
        })
    
        # OCR-resultaten
        ocr_el = ET.SubElement(res, "OCR")
    
   # Normalize input: either dict, or (labels, values)rden)
        #if isinstance(ocr_resultaten, dict):
        #    items = ocr_resultaten.items()
        #else:
   # expected same lengthengte
        print(type(ocr_labels), type(ocr_resultaten))
        items = zip(list(ocr_labels), list(ocr_resultaten), gevonden_lijst, verwacht_lijst)
    
        for lbl, txt, gevonden, verwacht in items:
            item = ET.SubElement(ocr_el, "Item", attrib={"label": str(lbl)})
            item.text = ('' if txt is None else str(txt))
            res = ET.SubElement(ocr_el, "Item", attrib={
                "resultaten_ocr": f"{'' if gevonden is None else str(gevonden)}",
                "XML_tekst": f"{'' if verwacht is None else str(verwacht)}"
            })

            #res = ET.SubElement(ocr_el, "Item", attrib={"resultaten_ocr": "gevonden", "XML_tekst": "correct"})
            #res.text = f"gevonden = {'' if gevonden is None else str(gevonden)}" + f"correct = {'' if verwacht is None else str(verwacht)}" 

        try:
            ET.indent(root, space="  ")
        except AttributeError:
            pass
    
        os.makedirs(save_dir, exist_ok=True)
        xml_path = os.path.join(save_dir, f"{ts}_resultaten_{foto_nr}.xml")
        ET.ElementTree(root).write(xml_path, encoding="utf-8", xml_declaration=True)
        print("XMrunnd")
        return xml_path

    
    
    NN_DIMENSIONS = (640, 640)
    
    labels_xml, etiket_xml, tekst_dict = parse_xml()
    Width, Height, format_hoek = etiket_xml
    
    PG_lijst = []
    for key in tekst_dict.keys():
        PG_lijst.append(str(tekst_dict[key]))
    
    print("PG_lijst: ", PG_lijst)
    
    visualizer = dai.RemoteConnection(serveFrontend=True, httpPort=8082) #http://<OAK_IP>:8082/?cid=&t=&streams=Video
    device = dai.Device()
    
    
    global IP
    ##global start_files, eind_files
    found = dai.Device.getAllAvailableDevices()
    info = found[0]
    IP = info.name
    
    tel_foto = 0
    fout_roteren = None

    #device_info = dai.DeviceInfo("172.16.193.81")
    
    #tekst_dict = {}
    etiket_binnen_grenzen_1 = None
    with dai.Pipeline(device) as pipeline: #dai.Pipeline(device)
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
        cam_q_in = cameraNode.inputControl.createInputQueue()
    
        ctrl = dai.CameraControl()
        
        # AAN ####################################
        #ctrl.setAutoFocusMode(dai.CameraControl.AutoFocusMode.CONTINUOUS_VIDEO)
        #ctrl.setControlMode(dai.CameraControl.ControlMode.AUTO)  # of USE_SCENE_MODE als je ook een scene gebruikt
    
        # UIT ####################################
        #ctrl.set3ABypass(True)
        ctrl.setAutoFocusMode(dai.CameraControl.AutoFocusMode.OFF)
        ctrl.setManualFocus(162) #160 bij 34 cm
        # Exposure manual (short, for less motion blur)
        ctrl.setManualExposure(800, 300) #200 #1600 #  # 4 (10) ms, ISO 200
        ctrl.setBrightness(9)
        
        # Sharpness (let op: 0-4 range)
        ctrl.setSharpness(1)
        ctrl.setContrast(1) #2
        ctrl.setAntiBandingMode(dai.CameraControl.AntiBandingMode.OFF)
    
        #####ctrl.setManualWhiteBalance(12000)
    
        #ctrl.setHdr(True)
    
        
        imageManip = pipeline.create(dai.node.ImageManip)
        imageManip.initialConfig.setOutputSize(320, 48)
    
        cam_q_in.send(ctrl)
    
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
        
        cam_queue = nn.passthrough.createOutputQueue() #2160
        video = cameraNode.requestOutput((1920, 1920) , type=dai.ImgFrame.Type.NV12, fps=30, enableUndistortion=True) #(1280, 720)
        video_output = video.createOutputQueue()
        nn1_queue = nn.passthrough.createOutputQueue()
        nn2_queue = nn.out.createOutputQueue()
        
    
        video_manip = pipeline.create(dai.node.ImageManip)
        video_manip.initialConfig.setOutputSize(1920, 1920)
        video_manip.initialConfig.setFrameType(dai.ImgFrame.Type.NV12) #dai.ImgFrame.Type.NV12, dai.ImgFrame.Type.BGR888i
        # Important: Increase the maximum frame buffer (1.2 MB should be enough)
        video_manip.setMaxOutputFrameSize(23520000) #13305708 (2160) # 1080x1080x3 (RGB) #3499200
    
        video_manip.initialConfig.addRotateDeg(90) # Turn 90 degrees clockwisek mee
        video.link(video_manip.inputImage)
    
        video_output = video_manip.out.createOutputQueue()
        q_size = 3
        video_output.setMaxSize(q_size)
    
        #video.link(benchmarkIn.input)
    
        nn_input = manip_nn.inputImage.createInputQueue()
        #config_nn_queue = manip_nn.inputConfig.createInputQueue()
        #video_manip.out.link(manip_nn.inputImage)
    
        image_queue = imageManip.inputImage.createInputQueue()
        config_queue = imageManip.inputConfig.createInputQueue()
    
        #ocr_out = annotation_node.text_annotations_output.createOutputQueue()
        resize_out_queue = imageManip.out.createOutputQueue()
        ocr_raw_queue = ocr_nn.out.createOutputQueue()
    
        ###ref_data = gather_data_node.input_reference.createInputQueue()
    
        #visualizer.addTopic("Video", video_manip.out, "images")
        #visualizer.addTopic("Detecties", nn.out, "images")
    
        teller = 0
        genomen_fotos = 0
    
        print("Pipeline created.")
        pipeline.start()
        #visualizer.registerPipeline(pipeline)
        gelezen_tekst = []
        tijd_rotatie = []
        lijst_fotos = []
        while pipeline.isRunning():
            resized = resize_out_queue.tryGet()
            n = 0
            if resized:
                n += 1
                frame_resized = (resized.getWidth(), resized.getHeight())
                print("[DEBUGResize node produces frame of size:e:", frame_resized)
    
            ocr_raw = ocr_raw_queue.tryGet()
            if ocr_raw:
                eind_ocr = timer()
                print("scores: ", ocr_raw.scores)
                print("classes: ", ocr_raw.classes)
                text = concat_strings_if_multiple(ocr_raw.classes)
                gelezen_tekst.append(text)
    
                if len(gelezen_tekst) >= len(tekst_dict.keys()):
                    tekst_resultaten = {
                    }
                    aantal_goed = 0 #NOT NEEDED???
                    genomen_foto = lijst_fotos[tel_foto]
                    tel_foto += 1
                    for tekst in range(len(gelezen_tekst)):
                        tekst_resultaten[tekst] = gelezen_tekst[tekst]
                    print("tekst_dict", tekst_dict)
                    gelezen_tekst = []
                    check_labels, gevonden_lijst, verwacht_lijst = controleren_tekst(tekst_resultaten, PG_lijst)
                    eind_model = timer()
                    rest_begin = timer()
                    print("time model after activation: ", eind_model - start_abs)
                    #print("tijden checken frames: ", tijd_frames)
                    print('\n') 
                    labels, waardes = tekst_dict.keys(), check_labels.values()

                    correct_model = all(x == True for x in check_labels.values()) and goede_rotatie and etiket_binnen_grenzen_1
                    
                    xml_pad = maak_xml(correct_model, genomen_foto, labels, waardes, gevonden_lijst, verwacht_lijst, goede_rotatie, etiket_binnen_grenzen_1, "/output2")
                    print("xml_pad: ", xml_pad)
                    
                    
    
    
                    zip_output_folder("/output2", "/output2.zip")#This will make the folder a zip file word
                    send_zip_file2()
                    if not correct_model:
                        print("send signal to Arduino that product is rejected")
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
    
            msg = output_script.tryGet()
            if msg is not None:
                data = marshal.loads(msg.getData())
                print("signaal ontvangen, frame word bepaald")
                if data:
                    start_abs = timer()
                    
                    aantal_goed = 0
                    frames = video_output.getAll() #Dit verzameld de frames tot en met q_size
                    tijd_lijst = []
                    gecheckte_frames = 0
                    while aantal_goed < 1 or gecheckte_frames == q_size:
                        for frame in frames:
                            tijd_beging = timer()
                            teller += 1
                            frame_color = frame.getCvFrame()
                            nn_input.send(frame)
                            pack = nn2_queue.get()
                            packet = pack.detections
                            
                            label_lijst = [d.label for d in packet]
                            locatie_lijst = [ [d.xmin, d.xmax, d.ymin, d.ymax] for d in packet]
                            confid_lijst = [d.confidence for d in packet]
                            box_gesorteerd = [hoeken_box_sorteren(box) for box in locatie_lijst]
                            unieke_klassen_obb, unieke_config_obb, unieke_rechthoeken_obb = filter_lijst_obb(label_lijst, confid_lijst, box_gesorteerd)
                            
                            afstand_lijst = np.array([
                                [box[1][0] - box[0][0], box[3][1] - box[0][1]]
                                for box in unieke_rechthoeken_obb
                            ])
                            #det_pakje = []
                            grootte_paketje = []
                            conf_pakje = []
                            #print( "afstand_lijst (x, y) : ", afstand_lijst)
                            #print( "label_lijst : ", label_lijst)
                            for idx, label in enumerate(unieke_klassen_obb):
                                if label == 4:
                                    conf_pakje.append(unieke_config_obb[idx])
                                    grootte_paketje.append(afstand_lijst[idx])
                            
                            tijd_eind = timer()
                            tijd_lijst.append(round(tijd_eind ,4))
        
                            
                       #The code below ensures that the test images are sent along. This takes time, but is useful for checking the results to see if the correct frame has been included.omen.
                            #im = Image.fromarray(frame_color)
                            #b, g, r = im.split()
                            #im = Image.merge("RGB", (r, g, b))
            
                            #im.save(f"{save_dir}/test_foto_{teller}_{round(tijd_eind - tijd_beging,4)}_.jpg", quality=85)  
                            #send_zip_file()
        
                            #print("tijd_lijst: ", tijd_lijst)


                            genomen_fotos += 1
                            lijst_fotos.append(genomen_fotos)
                            aantal_goed += 1
                            #Doe dit voor iedere frame
                            #------------------------------------#
                            gecheckte_frames += 1
                            if len(grootte_paketje) > 0: #Is the product found?
                                if not (grootte_paketje[0][0] >= 0.8 and 
                                        grootte_paketje[0][1] >= 0.4 and 
                                        conf_pakje[0] >= 0.7):
                                    print(" ⚠️ This frame does not meet the requirements.")
                                    print("product might not be completely in frame")
                                else:
                                    print("Er is een geschikte frame gevonden")
                                    genomen_fotos += 1
                                    lijst_fotos.append(genomen_fotos)
                                    aantal_goed += 1
                            else:
                                print(" ⚠️ This frame does not meet the requirements.")
                                print("frame does not contain product")
                            #------------------------------------#

                    #Start hier
                    if aantal_goed == 0:
                        print("⚠️⚠️ No frame fits the set requirements")
                        print(" (FOTO OPSLAAN?)")
                    else:
                        im = Image.fromarray(frame_color)
                        b, g, r = im.split()
                        im = Image.merge("RGB", (r, g, b))
                        im.save(f"{save_dir}/captured_foto_{genomen_fotos}.jpg", quality=85)  # JPEa lot faster and smaler einer
                        print("📸 photo taken")
            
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
                            
                            #roteren, hoek, rotatie, afb_obb_1 = hoek_vinden_simpel(unieke_klassen_obb, unieke_rechthoeken_obb, afb_obb_1)
            
                            if roteren == True:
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
                                        
                                #format_hoek = "90"
                                XML_rechthoeken, XML_labels, etiket_punten = xml_box(format_hoek, etiket_afb, labels_xml, Width, Height, hoek, rotatie, afb_obb_1)
            
                                #Add product packaging
                                for bbox, labels in zip(rechthoeken, unieke_klassen_obb):
                                    #print(f"label{labels} bbox{bbox}")
                                    if int(labels) == 4:
                                        XML_rechthoeken.append(bbox)
                                        XML_labels.append(0)
                                
                                eind_berekening = timer()
                                read_teken_alone(XML_rechthoeken, XML_labels, etiket_punten, afb_obb_1, tekst_dict)
                            else:
                                print("label is rejected")      #Add some code here that will do this.orgt.
                                
                        except Exception as e:
                            print(f"⚠️ Error processing NN results: {e}")
                            verwerking_model_goed = False

if __name__ == "__main__":
    main()