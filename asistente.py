# -*- coding: utf-8 -*-
"""Microsip Assistant V2.2 - local data and monitored RDP batches."""
import csv, ctypes, io, os, re, sqlite3, sys, time, unicodedata
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

APP = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'MicrosipAssistant'
APP.mkdir(parents=True, exist_ok=True)
DB = APP / 'inventario.sqlite3'

def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFD', str(s).upper()) if unicodedata.category(c) != 'Mn')
def excluded(name, line=''):
    return bool(re.search(r'\bNO\s+[ (]*USAR\w*\b|\bNO\s+SAR\s+ESTA\s+(?:CLAVE|CALVE)\b|\bNO\s+SE\s+USA\w*\b|\bDESCONTINUAD\w*\b', norm(name+' '+line)))
DISCONTINUED_LINE = 'NO USAR O DESCONTINUADOS'
def can_classify(name, line, target):
    return not excluded(name, line) or norm(target.strip()) == DISCONTINUED_LINE
def quantity(s):
    s=str(s).strip()
    if not re.fullmatch(r'\d+',s): raise ValueError('Usa una cantidad entera de 0 o más.')
    return int(s)
def decode_file(p):
    raw=Path(p).read_bytes()
    encs=['utf-16'] if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else ['utf-8-sig','cp1252','latin1']
    for enc in encs:
        try: return raw.decode(enc)
        except UnicodeError: pass
    raise ValueError('No se pudo leer el archivo.')

def parse_rows(text, sep='auto'):
    if sep=='auto':
        try: sep=csv.Sniffer().sniff(text[:10000], delimiters='\t;,|').delimiter
        except csv.Error: sep='\t'
    return [r for r in csv.reader(io.StringIO(text),delimiter=sep) if any(v.strip() for v in r)]

def proposal_records(rows,get,valid_line):
    if not rows: return {},['Archivo vacío.']
    header=[norm(v.strip()) for v in rows[0]]
    try:
        ki=header.index('CLAVE');ti=next(i for i,v in enumerate(header) if v in ('LINEA DESTINO','LINEA PROPUESTA'));ni=header.index('NOMBRE') if 'NOMBRE' in header else None
    except (ValueError,StopIteration):return {},['Encabezados requeridos: Clave y Línea destino; Nombre opcional.']
    records={};errors=[];seen=set()
    for i,row in enumerate(rows[1:],2):
        try:
            key=row[ki].strip();target=row[ti].strip();r=get(key)
            if not key or key in seen:raise ValueError('clave vacía o duplicada: '+key)
            seen.add(key)
            if not r:raise ValueError('clave desconocida: '+key)
            if ni is not None and ' '.join(norm(row[ni]).split())!=' '.join(norm(r['name']).split()):raise ValueError('nombre distinto al catálogo local: '+key)
            if not valid_line(target):raise ValueError('línea inexistente o vacía: '+target)
            if not can_classify(r['name'],r['line'],target):raise ValueError('NO USAR: destino no permitido: '+key)
            if target!=r['line']:records[key]=target
        except (IndexError,ValueError) as e:errors.append(f'Fila {i}: {e}')
    return records,errors

RULES=[('PISTON','PISTONES'),('PISTÓN','PISTONES'),('MAZA','MAZAS PARA RUEDAS'),('KIT DE EMBRAGUE','KIT DE EMBRAGUE'),('BANDA DE TIEMPO','BANDAS DE TIEMPO'),('CEDAZO','EMPAQUES Y CEDAZOS'),('EMPAQUE','EMPAQUES Y CEDAZOS'),('FILTRO','FILTROS')]

CLASS_SEARCH = (('key','f3'), ('text','key'), ('key','enter'), ('key','enter'), ('key','enter'))
CLASS_NAV_DEFAULT = ('enter','enter','down')
CLASS_LINE = (('text','target'), ('key','enter'))

def class_nav_keys(text):
    aliases={'↓':'down','abajo':'down','flecha abajo':'down','↑':'up','arriba':'up','izquierda':'left','derecha':'right'}
    keys=[aliases.get(k.strip().lower(),k.strip().lower()) for k in text.split(',') if k.strip()]
    if len(keys)>8 or any(k not in ('enter','tab','down','up','left','right') for k in keys):
        raise ValueError('Navegación: usa Enter, Tab o flechas separadas por coma; vacío para posicionamiento manual.')
    return tuple(keys)
CLASS_SAVE = (('key','f11'),)

def automatic_sequence(record, nav=CLASS_NAV_DEFAULT, authorized=False):
    if not authorized: raise ValueError('La tanda automática requiere autorización explícita.')
    return class_sequence('continuous',record,nav=nav)+list(CLASS_SAVE)


def class_sequence(stage, record, supervised=False, approved=False, nav=CLASS_NAV_DEFAULT, focus_approved=False):
    if stage=='search': seq=CLASS_SEARCH
    elif stage=='edit': seq=(('hotkey','ctrl+m'),)+tuple(('key',k) for k in class_nav_keys(','.join(nav)))
    elif stage=='line' and focus_approved: seq=CLASS_LINE
    elif stage in ('continuous','navigation_only'):
        if supervised: raise ValueError('La prueba continua no admite guardado.')
        keys=class_nav_keys(','.join(nav))
        if not keys: raise ValueError('La prueba continua requiere navegación configurada.')
        seq=CLASS_SEARCH+(('hotkey','ctrl+m'),)+tuple(('key',k) for k in keys)
        if stage=='continuous': seq+=CLASS_LINE
    elif stage=='save' and supervised and approved: seq=CLASS_SAVE
    else: raise ValueError('Etapa no permitida: escribir línea requiere confirmar el foco; F11 requiere modo supervisado y aprobación.')
    return [(kind, record[value] if kind=='text' else value) for kind,value in seq]

# Dedicated Windows arrow keys: scan set 1, E0 prefix via EXTENDEDKEY.
ARROW_SCANS = {'left': 0x4B, 'up': 0x48, 'right': 0x4D, 'down': 0x50}
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

def arrow_events(key):
    scan = ARROW_SCANS[key]
    flags = KEYEVENTF_SCANCODE | KEYEVENTF_EXTENDEDKEY
    return ((scan, flags), (scan, flags | KEYEVENTF_KEYUP))

def native_arrow(key, user32=None, hold=0.08):
    # Use fixed-width Windows ABI types; the union must also contain MOUSEINPUT
    # to match sizeof(INPUT) on both 32- and 64-bit Windows.
    from ctypes import Structure, Union, c_uint16, c_uint32, c_int32, c_size_t
    class KEYBDINPUT(Structure):
        _fields_ = [('wVk', c_uint16), ('wScan', c_uint16), ('dwFlags', c_uint32),
                    ('time', c_uint32), ('dwExtraInfo', c_size_t)]
    class MOUSEINPUT(Structure):
        _fields_ = [('dx', c_int32), ('dy', c_int32), ('mouseData', c_uint32),
                    ('dwFlags', c_uint32), ('time', c_uint32), ('dwExtraInfo', c_size_t)]
    class HARDWAREINPUT(Structure):
        _fields_ = [('uMsg', c_uint32), ('wParamL', c_uint16), ('wParamH', c_uint16)]
    class INPUTUNION(Union):
        _fields_ = [('ki', KEYBDINPUT), ('mi', MOUSEINPUT), ('hi', HARDWAREINPUT)]
    class INPUT(Structure):
        _fields_ = [('type', c_uint32), ('u', INPUTUNION)]
    if user32 is None:
        if sys.platform != 'win32': raise RuntimeError('Las flechas nativas requieren Windows.')
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.SendInput.argtypes = [c_uint32, ctypes.POINTER(INPUT), ctypes.c_int]
        user32.SendInput.restype = c_uint32
    def emit(event):
        scan, flags = event
        item = INPUT(); item.type = 1
        item.u.ki = KEYBDINPUT(0, scan, flags, 0, 0)
        if user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT)) != 1:
            raise RuntimeError('Windows no aceptó la flecha '+key+'. Revisa el estado remoto; no se enviarán más teclas.')
    down, up = arrow_events(key)
    emit(down)
    try:
        time.sleep(hold)
    finally:
        emit(up)

class Assistant:
    def __init__(self, root):
        self.root=root; root.title('Microsip Assistant | V2.2'); root.geometry('1160x730'); root.minsize(900,600)
        existed=DB.exists()
        self.db=sqlite3.connect(DB); self.db.row_factory=sqlite3.Row
        if existed:
            has_settings=self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone()
            migrated=has_settings and self.db.execute("SELECT 1 FROM settings WHERE k='v2_migration'").fetchone()
            if not (has_settings and self.db.execute("SELECT 1 FROM settings WHERE k='v22_migration'").fetchone()):
                backup=APP / ('respaldo_antes_V2_2_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.sqlite3')
                with sqlite3.connect(backup) as dest: self.db.backup(dest)
        self.db.executescript('''CREATE TABLE IF NOT EXISTS catalog(key TEXT PRIMARY KEY,name TEXT NOT NULL DEFAULT '',line TEXT NOT NULL DEFAULT '',qty INTEGER, target TEXT NOT NULL DEFAULT '',inv TEXT NOT NULL DEFAULT '',cls TEXT NOT NULL DEFAULT ''); CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY,ts TEXT DEFAULT (datetime('now','localtime')),action TEXT,key TEXT,detail TEXT); CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY,word TEXT,line TEXT); CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);''')
        if not self.db.execute("SELECT 1 FROM settings WHERE k='rules_init'").fetchone():
            self.db.executemany('INSERT INTO rules(word,line) VALUES(?,?)',RULES); self.db.execute("INSERT INTO settings VALUES('rules_init','1')"); self.db.commit()
        self.db.execute('CREATE TABLE IF NOT EXISTS lines(name TEXT PRIMARY KEY)')
        self.db.execute("INSERT OR IGNORE INTO settings VALUES('v2_migration','1')"); self.db.execute("INSERT OR IGNORE INTO settings VALUES('v22_migration','1')"); self.db.commit()
        self.busy=False; self.stop=False; self.job=None; self.pending=None; self.only_pending={}
        self.style=ttk.Style(); self.style.theme_use('clam'); self.style.configure('Treeview',rowheight=26); self.style.configure('TButton',padding=5); self.style.configure('Header.TLabel',font=('Segoe UI',19,'bold')); self.style.configure('Hint.TLabel',foreground='#475569')
        head=ttk.Frame(root,padding=(18,13)); head.pack(fill='x'); ttk.Label(head,text='Microsip Assistant',style='Header.TLabel').pack(side='left'); ttk.Label(head,text='V2.2  •  Inventario parcial  •  RDP vigilado',style='Hint.TLabel').pack(side='right')
        self.stats=tk.StringVar(); ttk.Label(root,textvariable=self.stats,padding=(18,3)).pack(anchor='w')
        self.tabs=ttk.Notebook(root); self.tabs.pack(fill='both',expand=True,padx=14,pady=8)
        self.frames={}
        for k,label in [('cat','Catálogo'),('inv','Inventario físico'),('cls','Clasificar artículos'),('log','Historial')]:
            f=ttk.Frame(self.tabs,padding=10); self.tabs.add(f,text=label); self.frames[k]=f
        self.filters={}; self.trees={}; self.counters={}
        self.build_catalog(); self.build_inventory(); self.build_class(); self.build_log()
        self.status=tk.StringVar(value='Listo. Importa un catálogo o agrega claves manualmente.')
        ttk.Label(root,textvariable=self.status,padding=(18,8),wraplength=1000).pack(fill='x')
        root.protocol('WM_DELETE_WINDOW',self.close); self.refresh()
    def log(self,action,key='',detail=''):
        self.db.execute('INSERT INTO log(action,key,detail) VALUES(?,?,?)',(action,key,detail)); self.db.commit()
    def button(self,bar,label,fn):
        ttk.Button(bar,text=label,command=fn).pack(side='left',padx=3,pady=3)
    def bar(self,parent):
        b=ttk.Frame(parent); b.pack(fill='x'); return b
    def setting(self,k,default=''):
        r=self.db.execute('SELECT v FROM settings WHERE k=?',(k,)).fetchone();return r[0] if r else default
    def save_settings(self,values):
        self.db.executemany('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)',values.items());self.db.commit()
    def valid_line(self,line):
        return bool(line.strip()) and bool(self.db.execute('SELECT (NOT EXISTS(SELECT 1 FROM lines)) OR EXISTS(SELECT 1 FROM lines WHERE name=?)',(line,)).fetchone()[0])
    def search(self,k,parent):
        b=self.bar(parent); ttk.Label(b,text='Buscar:').pack(side='left'); v=tk.StringVar(); self.filters[k]=v; e=ttk.Entry(b,textvariable=v,width=40); e.pack(side='left',padx=6); v.trace_add('write',lambda *_:self.refresh(k))
        if k in ('inv','cls'):
            cv=tk.BooleanVar(value=(k=='inv')); self.counters[k]=cv; ttk.Checkbutton(b,text='Ocultar NO USAR',variable=cv,command=lambda:self.refresh(k)).pack(side='left',padx=8)
        if k in ('inv','cls'):
            pv=tk.BooleanVar(value=False);self.only_pending[k]=pv
            ttk.Checkbutton(b,text='Solo pendientes',variable=pv,command=lambda:self.refresh(k)).pack(side='left',padx=5)
    def tree(self,k,parent,cols):
        box=ttk.Frame(parent); box.pack(fill='both',expand=True,pady=8); t=ttk.Treeview(box,columns=[c[0] for c in cols],show='headings',selectmode='extended'); sb=ttk.Scrollbar(box,orient='vertical',command=t.yview); t.configure(yscrollcommand=sb.set); sb.pack(side='right',fill='y'); t.pack(side='left',fill='both',expand=True)
        for id_,title,w in cols: t.heading(id_,text=title); t.column(id_,width=w,minwidth=65,stretch=id_=='name')
        t.tag_configure('excluded',foreground='#9b3333'); t.tag_configure('done',foreground='#187347'); self.trees[k]=t; return t
    def build_catalog(self):
        f=self.frames['cat']; b=self.bar(f); self.button(b,'Importar TXT / CSV',self.import_catalog); self.button(b,'Agregar / editar artículo',self.add_item); self.button(b,'Exportar catálogo',lambda:self.export('cat')); self.button(b,'Importar líneas reales',self.import_lines); self.search('cat',f)
        self.tree('cat',f,[('key','Clave exacta',145),('name','Nombre',430),('line','Línea actual',230),('state','Estado',130)])
        self.trees['cat'].bind('<Double-1>',lambda _:self.add_item())
        ttk.Label(f,text='La clave es el identificador. No se eliminan ceros iniciales, guiones ni prefijos.').pack(anchor='w')
    def build_inventory(self):
        f=self.frames['inv']; b=self.bar(f); self.button(b,'Capturar cantidad',self.edit_qty); self.button(b,'Importar conteos',self.import_counts); self.button(b,'Dejar sin contar',self.clear_qty); self.button(b,'Exportar conteos',lambda:self.export('inv')); self.button(b,'Nuevo conteo local',self.reset_counts)
        b=self.bar(f); self.button(b,'Enviar a Microsip (RDP)',self.send_inventory); self.button(b,'Marcar pendientes de envío',lambda:self.reset_status('inv')); self.search('inv',f)
        self.tree('inv',f,[('key','Clave',145),('name','Nombre',380),('line','Línea',170),('qty','Conteo físico',105),('state','Envío',150)])
        self.trees['inv'].bind('<Double-1>',lambda _:self.edit_qty()); ttk.Label(f,text='Vacío = no contado. 0 = contado sin existencias. El envío nunca pulsa Guardar.').pack(anchor='w')
    def build_class(self):
        f=self.frames['cls']; b=self.bar(f); self.button(b,'Sugerir por nombre',self.suggest); self.button(b,'Editar reglas',self.edit_rules); self.button(b,'Asignar línea destino',self.set_target); self.button(b,'Quitar propuesta',self.clear_target); self.button(b,'Exportar cambios',lambda:self.export('cls')); self.button(b,'Importar propuestas',self.import_proposals)
        b=self.bar(f); self.button(b,'Reclasificar en RDP (guiado)',self.classify); self.button(b,'Reclasificar por tandas',self.batch_classify); self.button(b,'Confirmar guardado manual',self.confirm_class); self.button(b,'Confirmar tanda revisada',self.confirm_batch_saved); self.button(b,'Seleccionar visibles',lambda:self.trees['cls'].selection_set(self.trees['cls'].get_children())); self.search('cls',f)
        self.tree('cls',f,[('key','Clave',135),('name','Nombre',350),('line','Línea actual',175),('target','Línea propuesta',175),('state','Estado',150)])
        self.trees['cls'].bind('<Double-1>',lambda _:self.set_target()); ttk.Label(f,text='Las sugerencias son locales. Confirma los nombres exactos de las líneas y guarda cada artículo en Microsip.').pack(anchor='w')
    def build_log(self):
        f=self.frames['log']; b=self.bar(f); self.button(b,'Actualizar',self.refresh); self.button(b,'Abrir carpeta de datos',lambda:os.startfile(APP) if sys.platform=='win32' else messagebox.showinfo('Datos',str(APP))); self.tree('log',f,[('ts','Fecha y hora',155),('action','Operación',180),('key','Clave',150),('name','Detalle',500)])
    def refresh(self,k=None):
        rows=list(self.db.execute('SELECT * FROM catalog ORDER BY key COLLATE NOCASE'))
        self.stats.set(f'Catálogo: {len(rows):,}   |   Contados: {sum(r["qty"] is not None and not excluded(r["name"],r["line"]) for r in rows):,}   |   Cambios de línea pendientes: {sum(bool(r["target"]) and r["target"]!=r["line"] for r in rows):,}')
        for tab in ([k] if k else self.trees):
            t=self.trees[tab]; old=t.selection(); t.delete(*t.get_children())
            if tab=='log':
                for r in self.db.execute('SELECT * FROM log ORDER BY id DESC LIMIT 3000'): t.insert('','end',values=(r['ts'],r['action'],r['key'],r['detail']))
                continue
            q=norm(self.filters[tab].get())
            for r in rows:
                bad=excluded(r['name'],r['line']); tag='excluded' if bad else ''
                if q not in norm(' '.join([r['key'],r['name'],r['line'],r['target']])): continue
                if tab in self.counters and self.counters[tab].get() and bad: continue
                if tab in self.only_pending and self.only_pending[tab].get():
                    if tab=='inv' and (bad or r['qty'] is None or r['inv']):continue
                    if tab=='cls' and (not r['target'] or r['target']==r['line']):continue
                if tab=='cat': values=(r['key'],r['name'],r['line'],'NO USAR' if bad else 'Activo')
                elif tab=='inv': values=(r['key'],r['name'],r['line'],'' if r['qty'] is None else r['qty'],r['inv'] or ('Pendiente' if r['qty'] is not None else 'Sin contar')); tag=tag or ('done' if r['inv'] else '')
                else: values=(r['key'],r['name'],r['line'],r['target'],r['cls'] or ('Propuesto' if r['target'] else 'Sin propuesta')); tag=tag or ('done' if r['cls']=='Confirmado manual' else '')
                t.insert('','end',iid=r['key'],values=values,tags=(tag,))
            keep=[x for x in old if t.exists(x)]
            if keep:t.selection_set(keep)
    def keys(self,k): return list(self.trees[k].selection())
    def get(self,key): return self.db.execute('SELECT * FROM catalog WHERE key=?',(key,)).fetchone()
    def blocked(self):
        if self.busy: messagebox.showwarning('En ejecución','Detén o termina la automatización primero.'); return True
        return False
    def add_item(self):
        if self.blocked():return
        selected=self.keys('cat'); old=self.get(selected[0]) if len(selected)==1 else None
        key=simpledialog.askstring('Artículo','Clave exacta:',initialvalue=old['key'] if old else '')
        if not key or not key.strip():return
        key=key.strip(); existing=self.get(key); name=simpledialog.askstring('Artículo','Nombre:',initialvalue=existing['name'] if existing else '')
        if name is None:return
        line=simpledialog.askstring('Artículo','Línea actual:',initialvalue=existing['line'] if existing else '')
        if line is None:return
        self.db.execute('INSERT INTO catalog(key,name,line) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET name=excluded.name,line=excluded.line',(key,name,line)); self.log('Editar catálogo',key,name); self.refresh()
    def mapping(self,kind):
        path=filedialog.askopenfilename(filetypes=[('Archivos de texto','*.csv *.txt *.tsv'),('Todos','*.*')]);
        if not path:return None
        try:text=decode_file(path); rows=parse_rows(text)
        except Exception as e:messagebox.showerror('Importación',str(e));return None
        if not rows:messagebox.showwarning('Importación','Archivo vacío.');return None
        win=tk.Toplevel(self.root); win.title('Configurar columnas'); win.geometry('820x510'); win.transient(self.root); win.grab_set(); result=[]
        sep=tk.StringVar(value='Automático'); hdr=tk.BooleanVar(value=True); fieldnames=['Clave','Nombre','Línea'] if kind=='cat' else ['Clave','Cantidad']; selectors={}; state={'rows':rows}
        b=ttk.Frame(win,padding=10); b.pack(fill='x'); ttk.Label(b,text='Separador:').pack(side='left'); cb=ttk.Combobox(b,textvariable=sep,state='readonly',values=['Automático','Tabulación','Punto y coma','Coma','Barra vertical'],width=18); cb.pack(side='left'); ttk.Checkbutton(b,text='Primera fila contiene encabezados',variable=hdr).pack(side='left',padx=12)
        view=tk.Text(win,height=10,wrap='none',font=('Consolas',10)); view.pack(fill='both',expand=True,padx=10,pady=5)
        fields=ttk.Frame(win,padding=10); fields.pack(fill='x')
        for n in fieldnames:
            r=ttk.Frame(fields); r.pack(fill='x',pady=3); ttk.Label(r,text=n,width=12).pack(side='left'); v=tk.StringVar(); c=ttk.Combobox(r,textvariable=v,state='readonly',width=62); c.pack(side='left'); selectors[n]=(v,c)
        def update(*_):
            try:rr=parse_rows(text,{'Automático':'auto','Tabulación':'\t','Punto y coma':';','Coma':',','Barra vertical':'|'}[sep.get()])
            except Exception:return
            state['rows']=rr; width=max((len(x) for x in rr[:100]),default=0); first=rr[0] if rr else []
            opts=['(Omitir)']+[f'{i+1}: {first[i][:60] if i<len(first) else ""}' for i in range(width)]
            view.configure(state='normal');view.delete('1.0','end');view.insert('end','\n'.join(' | '.join(row) for row in rr[:8]));view.configure(state='disabled')
            aliases={'Clave':['CLAVE','CODIGO','SKU'],'Nombre':['NOMBRE','DESCRIPCION','ARTICULO'],'Línea':['LINEA','CATEGORIA'],'Cantidad':['CANTIDAD','EXISTENCIA','CONTEO','FISICO']}
            for j,(n,(v,c)) in enumerate(selectors.items()):
                c['values']=opts; idx=next((i for i,x in enumerate(first) if hdr.get() and any(a in norm(x) for a in aliases[n])),None)
                if idx is None: idx=j if not hdr.get() and j<width else None
                v.set(opts[idx+1] if idx is not None else opts[0])
        def accept():
            m={n:(int(v.get().split(':',1)[0])-1 if v.get()!='(Omitir)' else None) for n,(v,c) in selectors.items()}
            if m['Clave'] is None or (kind=='inv' and m['Cantidad'] is None):messagebox.showerror('Columnas','Selecciona las columnas obligatorias.',parent=win);return
            if len([x for x in m.values() if x is not None])!=len(set(x for x in m.values() if x is not None)):messagebox.showerror('Columnas','No repitas columnas.',parent=win);return
            result.append((state['rows'][1 if hdr.get() else 0:],m));win.destroy()
        cb.bind('<<ComboboxSelected>>',update);hdr.trace_add('write',update);update();ttk.Button(win,text='Importar con esta configuración',command=accept).pack(pady=10);self.root.wait_window(win);return result[0] if result else None
    def import_lines(self):
        if self.blocked():return
        path=filedialog.askopenfilename(filetypes=[('TXT/CSV/TSV','*.txt *.csv *.tsv')])
        if not path:return
        try:
            raw=decode_file(path);rows=parse_rows(raw,'\t') if '\t' in raw else [[v] for v in raw.splitlines() if v.strip()]
            if not rows:raise ValueError('Archivo vacío.')
            first=norm(rows[0][0].strip());start=1 if first in ('LINEA','LINEAS','LINEA DE ARTICULOS','NOMBRE','CATEGORIA') else 0
            if any(len(r)!=1 for r in rows[start:]):raise ValueError('Usa un TXT de una sola columna: nombre exacto de la línea.')
            names=list(dict.fromkeys(r[0].strip() for r in rows[start:] if r[0].strip()))
            if not names:raise ValueError('No hay líneas.')
            if not messagebox.askyesno('Líneas reales',f'Se reemplazará la lista local de líneas permitidas ({len(names)}). No cambia artículos. ¿Continuar?'):return
            with self.db:
                self.db.execute('DELETE FROM lines');self.db.executemany('INSERT INTO lines VALUES(?)',[(v,) for v in names])
            self.log('Importar líneas',detail=str(len(names)));self.refresh()
        except Exception as e:messagebox.showerror('Líneas',str(e))
    def import_proposals(self):
        if self.blocked():return
        path=filedialog.askopenfilename(filetypes=[('TXT/CSV/TSV','*.txt *.csv *.tsv')])
        if not path:return
        try:
            records,errors=proposal_records(parse_rows(decode_file(path)),self.get,self.valid_line)
            if errors:raise ValueError('No se importó nada:\n'+'\n'.join(errors[:15]))
            if not records:raise ValueError('No hay propuestas nuevas.')
            sample='\n'.join(f'{k} → {v}' for k,v in list(records.items())[:6])
            if not messagebox.askyesno('Importar propuestas',f'{len(records)} propuestas por clave exacta (reemplazan propuestas locales de esas claves). No cambia Microsip.\n{sample}\n¿Continuar?'):return
            with self.db:self.db.executemany("UPDATE catalog SET target=?,cls='' WHERE key=?",[(v,k) for k,v in records.items()])
            self.log('Importar propuestas',detail=str(len(records)));self.refresh()
        except Exception as e:messagebox.showerror('Propuestas',str(e))
    def import_catalog(self):
        if self.blocked():return
        data=self.mapping('cat');
        if not data:return
        rows,m=data; records={}; duplicates=[]; bad=0
        for row in rows:
            try:
                key=row[m['Clave']].strip(); name=row[m['Nombre']].strip() if m['Nombre'] is not None else None; line=row[m['Línea']].strip() if m['Línea'] is not None else None
                if not key:raise ValueError()
                if key in records:duplicates.append(key);continue
                records[key]=(name,line)
            except (IndexError,ValueError):bad+=1
        if duplicates:messagebox.showerror('Claves duplicadas','No se importó nada. Corrige duplicados: '+', '.join(duplicates[:15]));return
        if not messagebox.askyesno('Confirmar importación',f'{len(records)} claves válidas; {bad} filas omitidas. Se actualizarán nombres/líneas seleccionados sin borrar conteos. ¿Continuar?'):return
        for key,(name,line) in records.items():
            old=self.get(key); self.db.execute('INSERT INTO catalog(key,name,line) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET name=excluded.name,line=excluded.line',(key,name if name is not None else (old['name'] if old else ''),line if line is not None else (old['line'] if old else '')))
        self.log('Importar catálogo',detail=f'{len(records)} registros; {bad} omitidos');self.refresh()
    def import_counts(self):
        if self.blocked():return
        data=self.mapping('inv');
        if not data:return
        rows,m=data; rec={}; errors=[]
        for i,row in enumerate(rows,1):
            try:
                key=row[m['Clave']].strip(); raw=row[m['Cantidad']].strip(); r=self.get(key)
                if not raw:continue
                if not r or excluded(r['name'],r['line']):raise ValueError('clave desconocida o NO USAR')
                if key in rec:raise ValueError('duplicado')
                rec[key]=quantity(raw)
            except (ValueError,IndexError) as e:errors.append(f'Fila {i}: {e}')
        if errors:messagebox.showerror('Conteos no importados','Corrige los errores:\n'+'\n'.join(errors[:12]));return
        if not messagebox.askyesno('Importar conteos',f'Se reemplazarán {len(rec)} conteos locales. ¿Continuar?'):return
        self.db.executemany("UPDATE catalog SET qty=?,inv='' WHERE key=?",[(q,k) for k,q in rec.items()]);self.log('Importar conteos',detail=str(len(rec)));self.refresh()
    def edit_qty(self):
        if self.blocked():return
        keys=self.keys('inv');
        if len(keys)!=1:messagebox.showinfo('Conteo','Selecciona un artículo.');return
        r=self.get(keys[0]);
        if excluded(r['name'],r['line']):messagebox.showwarning('NO USAR','Artículo excluido.');return
        raw=simpledialog.askstring('Conteo físico',f'{r["key"]} — {r["name"]}\nCantidad total (0 permitido):',initialvalue='' if r['qty'] is None else str(r['qty']))
        if raw is None:return
        try:q=quantity(raw)
        except ValueError as e:messagebox.showerror('Cantidad',str(e));return
        self.db.execute("UPDATE catalog SET qty=?,inv='' WHERE key=?",(q,r['key']));self.log('Conteo local',r['key'],str(q));self.refresh()
    def clear_qty(self):
        if self.blocked():return
        ks=self.keys('inv');
        if ks and messagebox.askyesno('Quitar conteo',f'¿Dejar {len(ks)} artículos sin contar?'):
            self.db.executemany("UPDATE catalog SET qty=NULL,inv='' WHERE key=?",[(k,) for k in ks]);self.log('Quitar conteos',detail=str(len(ks)));self.refresh()
    def reset_counts(self):
        if self.blocked():return
        if messagebox.askyesno('Nuevo conteo','Esto borra TODOS los conteos locales. Exporta primero si quieres conservarlos. No afecta Microsip. ¿Continuar?'):
            self.db.execute("UPDATE catalog SET qty=NULL,inv=''");self.log('Nuevo conteo');self.refresh()
    def reset_status(self,k):
        if self.blocked():return
        ks=self.keys(k)
        if ks and messagebox.askyesno('Reintentar','Verifica que las filas no estén ya en el documento remoto. ¿Marcar para reintentar?'):
            self.db.executemany("UPDATE catalog SET inv='' WHERE key=?",[(x,) for x in ks]);self.log('Reintentar envío',detail=str(len(ks)));self.refresh()
    def set_target(self):
        if self.blocked():return
        ks=self.keys('cls')
        if not ks:messagebox.showinfo('Clasificar','Selecciona artículos.');return
        win=tk.Toplevel(self.root);win.title('Línea destino');win.transient(self.root);win.grab_set();ttk.Label(win,text=f'{len(ks)} artículos. Escribe la línea exacta de Microsip:',padding=12).pack();v=tk.StringVar(); opts=[r[0] for r in self.db.execute('SELECT name FROM lines ORDER BY name')] or [r[0] for r in self.db.execute("SELECT DISTINCT line FROM catalog WHERE line<>'' ORDER BY line")];c=ttk.Combobox(win,textvariable=v,values=opts,width=50);c.pack(padx=12,pady=5);c.focus_set()
        if len(ks)==1:v.set(self.get(ks[0])['target'] or self.get(ks[0])['line'])
        def go():
            line=v.get().strip()
            if not self.valid_line(line):messagebox.showerror('Línea','La línea no está en el catálogo de líneas importado.',parent=win);return
            if any(not can_classify(self.get(k)['name'],self.get(k)['line'],line) for k in ks):
                messagebox.showwarning('NO USAR','Los artículos excluidos solo pueden asignarse a NO USAR O DESCONTINUADOS.',parent=win);return
            self.db.executemany("UPDATE catalog SET target=?,cls='' WHERE key=?",[(line,k) for k in ks]);self.log('Asignar línea local',detail=f'{len(ks)} → {line}');win.destroy();self.refresh()
        ttk.Button(win,text='Asignar',command=go).pack(pady=12);win.bind('<Return>',lambda _:go())
    def clear_target(self):
        if self.blocked():return
        ks=self.keys('cls');self.db.executemany("UPDATE catalog SET target='',cls='' WHERE key=?",[(k,) for k in ks]);self.log('Quitar propuestas',detail=str(len(ks)));self.refresh()
    def edit_rules(self):
        if self.blocked():return
        win=tk.Toplevel(self.root);win.title('Reglas de clasificación');win.geometry('650x470');win.transient(self.root);win.grab_set();ttk.Label(win,text='Una regla por línea: PALABRA = LÍNEA EXACTA. Primera coincidencia gana.',padding=10).pack();t=tk.Text(win,wrap='none');t.pack(fill='both',expand=True,padx=10);t.insert('1.0','\n'.join(f'{r[0]} = {r[1]}' for r in self.db.execute('SELECT word,line FROM rules ORDER BY id')))
        def save():
            rec=[]
            for ln in t.get('1.0','end').splitlines():
                if not ln.strip():continue
                a,sep,b=ln.partition('=')
                if not sep or not a.strip() or not b.strip():messagebox.showerror('Regla inválida',ln,parent=win);return
                rec.append((a.strip(),b.strip()))
            self.db.execute('DELETE FROM rules');self.db.executemany('INSERT INTO rules(word,line) VALUES(?,?)',rec);self.log('Editar reglas',detail=str(len(rec)));win.destroy()
        ttk.Button(win,text='Guardar reglas locales',command=save).pack(pady=10)
    def suggest(self):
        if self.blocked():return
        ks=self.keys('cls') or list(self.trees['cls'].get_children()); rules=list(self.db.execute('SELECT word,line FROM rules ORDER BY id')); n=0
        for key in ks:
            r=self.get(key)
            if r['target']:continue
            target=(DISCONTINUED_LINE if excluded(r['name'],r['line']) and self.valid_line(DISCONTINUED_LINE) else next((line for word,line in rules if norm(word) in norm(r['name']) and self.valid_line(line) and can_classify(r['name'],r['line'],line)),None))
            if target and norm(target)!=norm(r['line']):self.db.execute("UPDATE catalog SET target=?,cls='' WHERE key=?",(target,key));n+=1
        self.log('Sugerencias locales',detail=str(n));self.refresh();messagebox.showinfo('Sugerencias',f'{n} propuestas nuevas. Revísalas antes de enviar; las reglas iniciales son ejemplos.')
    def export(self,k):
        p=filedialog.asksaveasfilename(defaultextension='.csv',filetypes=[('CSV','*.csv'),('TXT tabulado','*.txt')]);
        if not p:return
        try:
            with open(p,'w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f,delimiter='\t' if p.lower().endswith('.txt') else ',');w.writerow({'cat':['Clave','Nombre','Línea'],'inv':['Clave','Cantidad'],'cls':['Clave','Nombre','Línea actual','Línea destino']}[k]);
                for r in self.db.execute('SELECT * FROM catalog ORDER BY key'):
                    if k=='cat':w.writerow([r['key'],r['name'],r['line']])
                    elif k=='inv' and r['qty'] is not None and not excluded(r['name'],r['line']):w.writerow([r['key'],r['qty']])
                    elif k=='cls' and r['target'] and r['target']!=r['line'] and self.valid_line(r['target']) and can_classify(r['name'],r['line'],r['target']):w.writerow([r['key'],r['name'],r['line'],r['target']])
            self.status.set('Exportado: '+p)
        except OSError as e:messagebox.showerror('Exportar',str(e))
    def rdp_ready(self):
        if sys.platform!='win32':messagebox.showerror('RDP','La automatización requiere Windows.');return False
        try:
            import pyautogui
            self.pga=pyautogui; self.pga.FAILSAFE=True; self.pga.PAUSE=0.12
        except ImportError:messagebox.showerror('Dependencia','Ejecuta Instalar_y_abrir.bat para instalar PyAutoGUI.');return False
        return True
    def foreground(self):
        u=ctypes.windll.user32; hwnd=u.GetForegroundWindow(); title=ctypes.create_unicode_buffer(512);u.GetWindowTextW(hwnd,title,512);cl=ctypes.create_unicode_buffer(256);u.GetClassNameW(hwnd,cl,256);return hwnd,title.value,cl.value
    def remote_window(self):
        h,title,cl=self.foreground(); text=norm(title+' '+cl)
        return h if h and any(x in text for x in ('TSC','REMOTE DESKTOP','ESCRITORIO REMOTO','WINDOWS APP','RDP')) else None
    def check_remote(self):
        if self.stop or ctypes.windll.user32.GetAsyncKeyState(0x1B)&0x8000:raise RuntimeError('Detenido por Escape.')
        if self.foreground()[0]!=self.remote:raise RuntimeError('La ventana activa cambió. No se enviaron más teclas.')
        if self.pga.position().x<=0 and self.pga.position().y<=0:raise RuntimeError('Parada de emergencia: esquina superior izquierda.')
    def remote_pause(self,seconds):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            self.check_remote();time.sleep(min(.05,max(0,end-time.monotonic())))
    def keys_send(self,seq):
        for k in seq:
            self.check_remote()
            if k in ARROW_SCANS: native_arrow(k)
            else: self.pga.press(k)
            self.remote_pause(self.delay) if getattr(self,'batch_auto_authorized',False) else time.sleep(self.delay)
    def send_text(self,text):
        self.check_remote()
        if self.mode=='Pegar (Ctrl+V)':
            self.root.clipboard_clear();self.root.clipboard_append(text);self.root.update_idletasks();time.sleep(max(.45,self.delay));self.check_remote();self.pga.hotkey('ctrl','v')
        else:
            if not re.fullmatch(r'[\x20-\x7e]+',text):raise RuntimeError('Hay caracteres no ASCII; utiliza el modo pegar.')
            for char in text:
                self.check_remote();self.pga.write(char);time.sleep(.04)
        self.remote_pause(self.delay) if getattr(self,'batch_auto_authorized',False) else time.sleep(self.delay)
    def parse_seq(self,s):
        seq=[x.strip().lower() for x in s.split(',') if x.strip()]
        if any(x not in ('tab','enter','right','left','up','down','f2') for x in seq) or len(seq)>8:raise ValueError('Secuencia inválida. Usa Tab, Enter, flechas o F2, separadas por coma.')
        return seq
    def send_inventory(self):
        if self.blocked() or not self.rdp_ready():return
        ks=self.keys('inv') or list(self.trees['inv'].get_children()); rows=[self.get(k) for k in ks];rows=[r for r in rows if r['qty'] is not None and not r['inv'] and not excluded(r['name'],r['line'])]
        if not rows:messagebox.showinfo('RDP','No hay conteos pendientes en la selección o filtro actual.');return
        win=tk.Toplevel(self.root);win.title('Configurar captura remota');win.geometry('650x490');win.transient(self.root);win.grab_set(); ttk.Label(win,text=f'{len(rows)} filas pendientes de captura (selección/filtro)',font=('Segoe UI',14,'bold'),padding=12).pack(anchor='w')
        values={}; defaults=[('Tras escribir la clave',self.setting('inv_after_key','Enter')),('Tras escribir cantidad',self.setting('inv_after_qty','Enter')),('Pausa entre acciones (segundos)',self.setting('inv_delay','1.5'))]
        for label,default in defaults:
            b=ttk.Frame(win,padding=5);b.pack(fill='x');ttk.Label(b,text=label,width=32).pack(side='left');v=tk.StringVar(value=default);ttk.Entry(b,textvariable=v).pack(side='left',fill='x',expand=True);values[label]=v
        mode=tk.StringVar(value=self.setting('inv_mode','Teclear')); ttk.Combobox(win,textvariable=mode,values=['Teclear','Pegar (Ctrl+V)'],state='readonly').pack(pady=6)
        limit=tk.StringVar(value='1');b=ttk.Frame(win);b.pack(pady=6);ttk.Label(b,text='Filas en esta tanda (0 = todas las pendientes)').pack(side='left');ttk.Entry(b,textvariable=limit,width=7).pack(side='left')
        review=tk.BooleanVar(value=True);ttk.Checkbutton(win,text='Pausar después de cada fila para revisar antes de continuar',variable=review).pack(pady=3)
        ttk.Label(win,text='Abre un inventario nuevo de prueba. Verifica fecha y almacén. Durante la cuenta regresiva, pon el cursor en la celda vacía de clave. Esc o esquina superior izquierda detienen el envío. No se detectan automáticamente los errores internos de Microsip.',wraplength=565,padding=10).pack()
        def start():
            try:
                self.after_key=self.parse_seq(values[defaults[0][0]].get());self.after_qty=self.parse_seq(values[defaults[1][0]].get());self.delay=float(values[defaults[2][0]].get());n=quantity(limit.get())
                if n==0:n=len(rows)
                if not .2<=self.delay<=10 or not 1<=n<=len(rows):raise ValueError('Pausa 0.2–10 segundos y tanda de 0 (todas) o 1 hasta el total pendiente.')
                if not self.after_key or not self.after_qty:raise ValueError('Las dos secuencias deben contener al menos una tecla.')
            except ValueError as e:messagebox.showerror('Configuración',str(e),parent=win);return
            if n>1 and not messagebox.askyesno('Captura por tanda','¿Ya verificaste con una fila que la secuencia funciona? No se comprueba el contenido de cada celda automáticamente. Revisa todas las filas y detén ante cualquier error.',parent=win):return
            self.review_each=review.get();self.mode=mode.get();self.save_settings({'inv_after_key':values[defaults[0][0]].get(),'inv_after_qty':values[defaults[1][0]].get(),'inv_delay':str(self.delay),'inv_mode':self.mode});win.destroy();self.job=rows[:n];self.start_remote('inv')
        ttk.Button(win,text='Iniciar cuenta regresiva (6 s)',command=start).pack(pady=7)
    def start_remote(self,kind):
        self.busy=True;self.stop=False;self.kind=kind;self.root.iconify(); self.root.after(6000,self.run_remote)
    def run_remote(self):
        result='';current=None
        try:
            self.remote=self.remote_window()
            if not self.remote:raise RuntimeError('No se detectó Escritorio Remoto activo. No se enviaron teclas.')
            if self.kind=='inv':
                sent=0
                for r in self.job:
                    current=r['key'];self.check_remote(); self.send_text(current); self.keys_send(self.after_key);self.send_text(str(r['qty']));self.keys_send(self.after_qty)
                    self.db.execute("UPDATE catalog SET inv='Enviado / revisar' WHERE key=?",(current,));self.log('Teclas enviadas (sin verificar)',current,str(r['qty']));current=None;sent+=1
                    if self.review_each and sent<len(self.job):
                        self.root.deiconify()
                        if not messagebox.askyesno('Revisión de fila',f'{r["key"]}: {r["qty"]}. Comprueba la fila y que el cursor esté en la próxima clave vacía. ¿Continuar? Al aceptar tendrás 6 segundos para volver a RDP.'):
                            raise RuntimeError('Tanda detenida por el usuario; las filas restantes siguen pendientes.')
                        self.root.iconify();self.root.update_idletasks();time.sleep(6);self.check_remote()
                result=f'Se enviaron las teclas de {sent} filas. Revisa todas en Microsip antes de guardar. No se guardó automáticamente.'
            elif self.kind=='cls_search':
                r=self.pending;current=r['key'];self.send_text(current);self.keys_send(self.search_seq)
                result='Clave enviada. Comprueba que abriste el artículo exacto antes de enviar la línea. No se guardó nada.'
            else:
                r=self.pending; current=r['key'];self.send_text(r['target']);self.keys_send(self.line_seq);self.log('Línea tecleada (sin verificar)',current,r['target']);self.db.execute("UPDATE catalog SET cls='Revisar en Microsip' WHERE key=?",(current,));self.db.commit();result='Texto de línea enviado. Verifica clave, línea exacta y que se seleccionó la opción correcta. Guarda tú mismo si procede.'
        except Exception as e:
            if current:
                if self.kind=='inv':self.db.execute("UPDATE catalog SET inv='Interrumpido / revisar' WHERE key=?",(current,))
                self.log('Interrupción',current,str(e))
            result=f'Detenido: {e}. Revisa el documento remoto; puede haber una fila parcialmente escrita. No reintentes sin comprobarlo.'
        finally:
            self.busy=False;self.root.deiconify();self.refresh();self.status.set(result);messagebox.showinfo('Resultado RDP',result)
            if self.kind in ('cls','cls_search') and getattr(self,'class_queue',[]):self.class_dialog()
    def batch_classify(self):
        if self.blocked() or not self.rdp_ready():return
        selected=self.keys('cls');ks=selected or list(self.trees['cls'].get_children())
        rows=[dict(self.get(k)) for k in ks]
        rows=[r for r in rows if r['target'] and r['target']!=r['line'] and self.valid_line(r['target']) and can_classify(r['name'],r['line'],r['target']) and not r['cls'].startswith(('V2.1 /','V2.1.1 /','V2.1.2 /','V2.1.3 /','V2.2 /'))]
        if not rows:messagebox.showinfo('Tandas','No hay propuestas nuevas en la selección/filtro. Si hay una operación V2.1 pendiente de revisión, comprueba Microsip y confirma manualmente o vuelve a asignar la propuesta tras descartar los cambios.');return
        win=tk.Toplevel(self.root);win.title('Reclasificación por tandas V2.2');win.geometry('790x710');win.transient(self.root);win.grab_set()
        ttk.Label(win,text=f'{len(rows)} propuestas disponibles',font=('Segoe UI',15,'bold'),padding=12).pack(anchor='w')
        ttk.Label(win,text='F3 → clave → Enter × 3 → Ctrl+M → navegación configurable → línea → Enter. Las pruebas continuas no cambian de ventana durante la secuencia ni envían F11.',wraplength=690,padding=10).pack(anchor='w')
        mode=tk.StringVar(value='Navegacion');ttk.Radiobutton(win,text='Prueba continua sin guardar (1 artículo, sin confirmaciones intermedias)',variable=mode,value='Continua').pack(anchor='w',padx=15)
        ttk.Radiobutton(win,text='Prueba continua solo navegación (no escribe la línea)',variable=mode,value='Navegacion').pack(anchor='w',padx=15)
        ttk.Radiobutton(win,text='Prueba guiada sin guardar (con revisiones)',variable=mode,value='Prueba sin guardar').pack(anchor='w',padx=15)
        ttk.Radiobutton(win,text='Supervisado (aprobar cada clave, línea y guardado)',variable=mode,value='Supervisado').pack(anchor='w',padx=15)
        ttk.Radiobutton(win,text='Automático vigilado (F11 real, sin confirmaciones intermedias)',variable=mode,value='Automatico').pack(anchor='w',padx=15)
        ttk.Label(win,text='Automático: selecciona explícitamente las claves. Requiere haber probado F11 y el regreso al catálogo. No detecta errores dentro de RDP ni confirma el guardado.',wraplength=690,padding=8).pack(anchor='w')
        delay=tk.StringVar(value=self.setting('batch_delay','1.5'));limit=tk.StringVar(value='1');entrymode=tk.StringVar(value=self.setting('batch_text_mode','Teclear'));nav=tk.StringVar(value=self.setting('batch_nav','Enter,Enter,Down'))
        for label,var in [('Pausa entre acciones (0.5–10 s)',delay),('Artículos por tanda (0 = todos)',limit),('Navegación después de Ctrl+M',nav)]:
            b=self.bar(win);ttk.Label(b,text=label,width=36).pack(side='left',padx=10);ttk.Entry(b,textvariable=var,width=30).pack(side='left')
        ttk.Label(win,text='Flechas nativas de Windows (códigos extendidos). Ejemplo: Enter,Enter,Down. Vacío = posicionamiento manual solo en modo guiado/supervisado. Las pruebas continuas requieren una secuencia de navegación.',wraplength=690,padding=6).pack(anchor='w')
        ttk.Combobox(win,textvariable=entrymode,values=['Teclear','Pegar (Ctrl+V)'],state='readonly').pack(pady=6)
        ttk.Label(win,text='Inicia desde el catálogo de Artículos en RDP, sin fichas abiertas. En modo continuo tendrás 6 segundos al inicio; en los modos guiados, antes de cada etapa. Si aparece un error, no continúes. Esc o esquina superior izquierda detienen la ejecución; F12 nunca se envía.',wraplength=690,padding=10).pack(anchor='w')
        def start():
            try:
                d=float(delay.get());n=quantity(limit.get());n=n or len(rows);nav_keys=class_nav_keys(nav.get())
                if not .5<=d<=10 or not 1<=n<=len(rows):raise ValueError('Pausa o tamaño de tanda fuera del rango.')
                supervised=mode.get()=='Supervisado'
                automatic=mode.get()=='Automatico'
                if automatic and not selected:raise ValueError('Selecciona explícitamente los artículos para la tanda automática.')
                stage={'Continua':'continuous','Navegacion':'navigation_only'}.get(mode.get(),'automatic' if automatic else 'search')
                if stage!='search' and not nav_keys:raise ValueError('Configura las teclas de navegación para la prueba continua.')
                chosen=rows[:n if supervised or automatic else 1]
                if entrymode.get()=='Teclear' and any(not re.fullmatch(r'[\x20-\x7e]+',r[f]) for r in chosen for f in ('key','target')):raise ValueError('Selecciona Pegar para claves o líneas con caracteres no ASCII.')
            except ValueError as e:messagebox.showerror('Configuración',str(e),parent=win);return
            warning=f'{len(chosen)} artículo(s). Verifica que estás autorizado y que el catálogo está abierto. No se verifican automáticamente los diálogos internos de Microsip.'
            if stage not in ('search','automatic'):warning+=f'\n\nPrueba continua: {chosen[0]["key"]}. No se enviará F11 ni F12. Si el foco es incorrecto, el texto puede entrar en otro campo. Usa una ficha de prueba y descarta los cambios sin guardar. Escape o la esquina superior izquierda detienen el envío.'
            if automatic:
                warning+='\n\nGUARDADO REAL: F11 se enviará en cada ficha sin nuevas confirmaciones. Debes vigilar la sesión y detener ante cualquier error. No se reconoce el contenido interno de Microsip. Comienza con 1 y revisa el resultado. Los guardados quedan pendientes de verificar en la app.\n\n'+ '\n'.join(f'{r["key"]} → {r["target"]}' for r in chosen[:8])
                if len(chosen)>8:warning+=f'\n… y {len(chosen)-8} más.'
                if not messagebox.askyesno('Confirmar F11', '¿Ya comprobaste manualmente que F11 guarda la ficha correcta y vuelve al catálogo sin errores? ¿Tienes autorización para guardar estos cambios?',parent=win,default='no'):return
            if not messagebox.askyesno('Iniciar',warning+'\n\n¿Continuar?',parent=win,default='no'):return
            self.delay=d;self.mode=entrymode.get();self.save_settings({'batch_delay':str(d),'batch_text_mode':self.mode,'batch_nav':nav.get()});self.batch_nav=nav_keys;self.batch_focus_approved=False;self.batch_rows=chosen;self.batch_index=0;self.batch_supervised=supervised;self.batch_hwnd=None;self.batch_approved=False;self.batch_auto_authorized=automatic;self.busy=True;self.stop=False;win.destroy();self.batch_schedule(stage)
        ttk.Button(win,text='Iniciar cuenta regresiva (6 s)',command=start).pack(pady=10)
    def batch_schedule(self,stage):
        self.root.iconify();self.root.after(6000,lambda:self.batch_run(stage))
    def batch_finish(self,message):
        self.busy=False;self.root.deiconify();self.status.set(message);self.refresh();messagebox.showinfo('Reclasificación V2.2',message)
    def batch_state(self,r,state,detail=''):
        self.db.execute('UPDATE catalog SET cls=? WHERE key=?',('V2.2 / '+state,r['key']));self.log('Reclasificación V2.2: '+state,r['key'],detail)
    def batch_run(self,stage):
        if stage=='automatic':
            self.run_automatic_classification();return
        r=self.batch_rows[self.batch_index];title=f'{self.batch_index+1}/{len(self.batch_rows)} · {r["key"]}'
        try:
            live=self.get(r['key'])
            if not live or live['target']!=r['target'] or not self.valid_line(r['target']) or not can_classify(live['name'],live['line'],r['target']):raise RuntimeError('La propuesta ya no es válida.')
            hwnd=self.remote_window()
            if not hwnd or (self.batch_hwnd is not None and hwnd!=self.batch_hwnd):raise RuntimeError('No se detectó la misma ventana RDP activa.')
            self.batch_hwnd=hwnd;self.remote=hwnd
            seq=class_sequence(stage,r,self.batch_supervised,self.batch_approved,self.batch_nav,self.batch_focus_approved)
            self.batch_focus_approved=False
            self.batch_state(r,'Revisar',f'Inicio etapa {stage}; destino {r["target"]}')
            for kind,value in seq:
                if kind=='text':self.send_text(value)
                elif kind=='key':self.keys_send([value])
                elif kind=='hotkey':self.check_remote();self.pga.hotkey(*value.split('+'));time.sleep(self.delay)
            if stage in ('continuous','navigation_only'):
                self.batch_state(r,'Prueba continua / revisar',f'{stage}: {r["target"]}; sin F11/F12')
                detail=('Comprueba si el desplegable de Línea del artículo está abierto y enfocado. No se escribió la línea.' if stage=='navigation_only' else f'Comprueba la clave {r["key"]}, que el nombre original siga intacto y que la línea sea {r["target"]}.')
                self.batch_finish('Prueba continua terminada SIN F11 ni F12. '+detail+' Descarta la edición sin guardar. No se actualizó la línea local.');return
            self.root.deiconify();self.root.update_idletasks()
            if stage=='search':
                if messagebox.askyesno(title,f'Comprueba en RDP que la ficha abierta es exactamente {r["key"]}: {r["name"]}. Debe estar en modo consulta, sin diálogos. ¿Es correcto?\n\nSí: vuelve a RDP en 6 s; se enviará Ctrl+M y la navegación, SIN escribir la línea. No: se detiene.',default='no'):
                    self.batch_schedule('edit');return
                self.batch_finish('Detenido sin enviar edición. Comprueba la ficha antes de reintentar.');return
            if stage=='edit':
                self.batch_state(r,'Foco pendiente / revisar',','.join(self.batch_nav))
                if messagebox.askyesno(title, f'PAUSA DE SEGURIDAD: todavía NO se escribió la categoría.\n\nEn RDP verifica que el nombre original sigue intacto, la clave es {r["key"]} y el desplegable de Línea del artículo está abierto y enfocado. Si no, puedes colocar el foco manualmente.\n\n¿Confirmas que el campo correcto está listo? Sí: tendrás 6 s para volver a ese mismo campo sin cambiar el foco. No: se detiene sin escribir ni guardar.',default='no'):
                    self.batch_focus_approved=True;self.batch_schedule('line');return
                self.batch_finish('Detenido antes de escribir la línea. Descarta la edición si es necesario. No se envió F11.');return
            if stage=='line':
                self.batch_state(r,'Línea enviada / revisar',r['target'])
                if not self.batch_supervised:
                    self.batch_finish(f'Prueba terminada SIN F11. Comprueba la clave {r["key"]} y la línea {r["target"]} en RDP. Descarta la edición si no quieres guardarla. No se actualizó la línea local.');return
                if messagebox.askyesno(title,f'Verifica en RDP la clave exacta {r["key"]}, que el nombre original {r["name"]} permanezca intacto y que la línea seleccionada sea exactamente {r["target"]}. No debe haber errores ni cambios adicionales.\n\n¿Autorizas guardar ESTA ficha con F11? Tras aceptar, vuelve a esa misma ficha en 6 s.',default='no'):
                    self.batch_approved=True;self.batch_schedule('save');return
                self.batch_finish('Guardado no autorizado. Revisa o descarta la ficha en Microsip.');return
            self.batch_approved=False;self.batch_state(r,'F11 enviado / verificar',r['target'])
            if not messagebox.askyesno(title,f'¿Comprobaste que F11 guardó correctamente {r["key"]} con la línea {r["target"]} y que regresaste al catálogo de Artículos sin errores?\n\nNo marques Sí si no lo verificaste.',default='no'):
                self.batch_finish('Guardado sin confirmar. El catálogo local no se actualizó; revisa Microsip antes de reintentar.');return
            self.mark_class(r['key']);self.batch_index+=1
            if self.batch_index>=len(self.batch_rows):self.batch_finish(f'{self.batch_index} artículo(s) con guardado confirmado por ti.');return
            nxt=self.batch_rows[self.batch_index]
            if not messagebox.askyesno('Siguiente artículo',f'Siguiente: {nxt["key"]} → {nxt["target"]}. ¿Continuar desde el catálogo? Tendrás 6 segundos para volver a RDP.',default='no'):
                self.batch_finish(f'Tanda detenida. {self.batch_index} guardados confirmados; los restantes siguen pendientes.');return
            self.batch_schedule('search')
        except Exception as e:
            self.batch_approved=False;self.batch_state(r,'Interrumpido / revisar',str(e));self.batch_finish(f'Detenido: {e}. Revisa la ficha remota; no reintentes sin comprobar qué ocurrió. No se confirmó ningún cambio de esta etapa.')
    def run_automatic_classification(self):
        # Single foreground RDP session; never claim remote content was verified.
        sent=0; current=None
        try:
            if not self.batch_auto_authorized:raise RuntimeError('Tanda no autorizada.')
            hwnd=self.remote_window()
            if not hwnd:raise RuntimeError('No se detectó RDP activo.')
            self.batch_hwnd=hwnd;self.remote=hwnd
            for r in self.batch_rows:
                self.check_remote()
                live=self.get(r['key'])
                if not live or live['target']!=r['target'] or live['name']!=r['name'] or live['line']!=r['line'] or not self.valid_line(r['target']) or not can_classify(live['name'],live['line'],r['target']) or live['cls'].startswith(('V2.1 /','V2.1.1 /','V2.1.2 /','V2.1.3 /','V2.2 /')):
                    raise RuntimeError('Propuesta ya no válida o pendiente de revisión: '+r['key'])
                current=r
                seq=automatic_sequence(r,self.batch_nav,authorized=self.batch_auto_authorized)
                self.batch_state(r,'Automático en curso / revisar',r['target'])
                for kind,value in seq:
                    self.check_remote()
                    if kind=='text':self.send_text(value)
                    elif kind=='key':
                        if value=='f11':self.batch_state(r,'F11 por enviar / verificar',r['target'])
                        self.keys_send([value])
                    elif kind=='hotkey':self.pga.hotkey(*value.split('+'));self.remote_pause(self.delay)
                self.batch_state(r,'F11 enviado / verificar',r['target']);sent+=1;current=None
                # Extra time for Microsip to close the record and return to catalog.
                self.remote_pause(max(1.0,self.delay));self.check_remote()
            self.batch_finish(f'F11 enviado en {sent} artículo(s). No se ha confirmado el guardado. Comprueba cada ficha en Microsip y usa Confirmar tanda revisada. No se modificó la línea local.')
        except Exception as e:
            if current is not None:self.batch_state(current,'Interrumpido / revisar',str(e))
            self.batch_finish(f'Detenido: {e}. F11 enviado en {sent} ficha(s) completas. Revisa las fichas y el artículo interrumpido antes de reintentar. Las restantes no se enviaron.')
        finally:self.batch_auto_authorized=False
    def confirm_batch_saved(self):
        if self.blocked():return
        ks=self.keys('cls')
        rows=[self.get(k) for k in ks]
        if not rows or any(not r or r['cls']!='V2.2 / F11 enviado / verificar' or not r['target'] or not self.valid_line(r['target']) or not can_classify(r['name'],r['line'],r['target']) for r in rows):
            messagebox.showinfo('Confirmar tanda','Selecciona exclusivamente artículos con estado V2.2 / F11 enviado / verificar. Los interrumpidos se revisan individualmente.');return
        if not messagebox.askyesno('Confirmar tanda revisada',f'¿Verificaste en Microsip cada una de las {len(rows)} fichas seleccionadas, su clave, nombre original y línea guardada? Esto solo actualiza el catálogo local.',default='no'):return
        with self.db:
            for r in rows:
                self.db.execute("UPDATE catalog SET line=target,target='',cls='Confirmado manual' WHERE key=?",(r['key'],))
                self.db.execute('INSERT INTO log(action,key,detail) VALUES(?,?,?)',('Guardado de tanda confirmado por usuario',r['key'],r['target']))
        self.refresh()
    def classify(self):
        if self.blocked():return
        ks=self.keys('cls') or list(self.trees['cls'].get_children());rows=[self.get(k) for k in ks];rows=[r for r in rows if r['target'] and r['target']!=r['line'] and self.valid_line(r['target']) and can_classify(r['name'],r['line'],r['target'])]
        if not rows:messagebox.showinfo('Clasificar','No hay propuestas pendientes. Asigna o sugiere una línea primero.');return
        self.class_queue=[r['key'] for r in rows];self.class_dialog()
    def class_dialog(self):
        if not self.class_queue:return
        r=self.get(self.class_queue[0]); self.pending=r;win=tk.Toplevel(self.root);win.title('Reclasificación guiada');win.geometry('730x535');win.transient(self.root);win.grab_set()
        ttk.Label(win,text=f'{len(self.class_queue)} cambios en cola',font=('Segoe UI',14,'bold'),padding=12).pack(anchor='w')
        ttk.Label(win,text=f'Clave: {r["key"]}\nNombre: {r["name"]}\nLínea actual: {r["line"]}\nDestino: {r["target"]}',wraplength=620,padding=10).pack(anchor='w')
        def copy(s):self.root.clipboard_clear();self.root.clipboard_append(s);self.root.update_idletasks()
        b=self.bar(win);self.button(b,'Copiar clave',lambda:copy(r['key']));self.button(b,'Copiar línea destino',lambda:copy(r['target']))
        ttk.Label(win,text='1. Abre el artículo en Microsip por su clave exacta.\n2. Verifica la clave principal y selecciona el campo Línea del artículo.\n3. Selecciona la línea manualmente o prueba el envío de texto.\n4. Revisa la línea y guarda en Microsip; después confirma aquí.',wraplength=620,padding=10).pack(anchor='w')
        mode=tk.StringVar(value=self.setting('cls_mode','Teclear'));ttk.Combobox(win,textvariable=mode,values=['Teclear','Pegar (Ctrl+V)'],state='readonly').pack()
        search_keys=tk.StringVar(value=self.setting('cls_search_seq','Enter,Enter,Enter'));line_keys=tk.StringVar(value=self.setting('cls_line_seq',''))
        for label,var in [('Tras escribir clave en búsqueda',search_keys),('Tras escribir línea (vacío = ninguna tecla)',line_keys)]:
            b=self.bar(win);ttk.Label(b,text=label,width=42).pack(side='left');ttk.Entry(b,textvariable=var,width=20).pack(side='left')
        def search_send():
            if not self.rdp_ready():return
            try:self.search_seq=self.parse_seq(search_keys.get())
            except ValueError as e:messagebox.showerror('Teclas',str(e),parent=win);return
            if not messagebox.askyesno('Buscar clave','Enfoca el campo de búsqueda POR CLAVE en Microsip y selecciona su contenido. Se escribirá la clave y la secuencia indicada. Comprueba manualmente el resultado.',parent=win):return
            self.mode=mode.get();self.delay=1.5;self.save_settings({'cls_mode':self.mode,'cls_search_seq':search_keys.get(),'cls_line_seq':line_keys.get()});win.destroy();self.start_remote('cls_search')
        def send():
            if not self.rdp_ready():return
            try:self.line_seq=self.parse_seq(line_keys.get())
            except ValueError as e:messagebox.showerror('Teclas',str(e),parent=win);return
            if not messagebox.askyesno('Enviar línea','¿Verificaste la clave principal exacta? Enfoca el campo Línea del artículo y selecciona su texto. Se escribirá el destino y las teclas configuradas. Deja la secuencia vacía hasta probarla; Enter podría guardar según la ventana. ¿Continuar?',parent=win):return
            self.mode=mode.get();self.delay=1.5;self.save_settings({'cls_mode':self.mode,'cls_search_seq':search_keys.get(),'cls_line_seq':line_keys.get()});win.destroy();self.start_remote('cls')
        def next_one(confirm=False):
            if confirm:
                if not messagebox.askyesno('Confirmación','¿Verificaste la clave y el cambio guardado en Microsip?',parent=win):return
                self.mark_class(r['key'])
            self.class_queue.pop(0);win.destroy();self.class_dialog()
        b=self.bar(win);self.button(b,'Buscar clave en 6 s',search_send);self.button(b,'Enviar línea en 6 s',send);self.button(b,'Confirmar guardado y siguiente',lambda:next_one(True));self.button(b,'Omitir',next_one)
    def mark_class(self,key):
        r=self.get(key)
        if not r['target'] or not self.valid_line(r['target']) or not can_classify(r['name'],r['line'],r['target']):
            messagebox.showwarning('Clasificar','Destino no permitido.');return
        self.db.execute("UPDATE catalog SET line=target,target='',cls='Confirmado manual' WHERE key=?",(key,));self.log('Guardado confirmado por usuario',key,r['target']);self.refresh()
    def confirm_class(self):
        if self.blocked():return
        ks=self.keys('cls');
        if len(ks)!=1 or not self.get(ks[0])['target']:messagebox.showinfo('Confirmar','Selecciona un artículo con línea propuesta.');return
        if messagebox.askyesno('Confirmar','¿Comprobaste que el artículo exacto se guardó con la línea correcta en Microsip?'):self.mark_class(ks[0])
    def close(self):
        if self.busy:return
        self.db.close();self.root.destroy()

if __name__=='__main__':
    root=tk.Tk();app=Assistant(root);root.mainloop()
