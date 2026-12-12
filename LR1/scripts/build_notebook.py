from pathlib import Path
import nbformat as n
from nbclient import NotebookClient
root=Path(__file__).resolve().parents[1]
nb=n.v4.new_notebook(metadata={'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'}})
def md(s):nb.cells.append(n.v4.new_markdown_cell(s))
def code(s):nb.cells.append(n.v4.new_code_cell(s))
md('# ЛР1. Крок 6 — первинний аналіз даних\nСинтетичні спостереження та окремий, нерозмічений Snapshot. Мета — опис даних, не навчання або підбір моделей. Рішення про обробку ознак приймаються за train; статистика розбиття використовується тільки для аудиту.')
code('''from pathlib import Path
import sys, json, hashlib, platform
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import Image, display
ROOT = Path.cwd() if (Path.cwd()/'scripts').exists() else Path.cwd().parent
sys.path.insert(0,str(ROOT/'scripts'))
from generate import FEATURES
from check_data import check
check()
D=ROOT/'data'/'synthetic'; O=ROOT/'results'; O.mkdir(exist_ok=True)
f=pd.read_csv(D/'features.csv'); l=pd.read_csv(D/'labels.csv'); t=pd.read_csv(D/'transfers.csv'); v=pd.read_csv(D/'votes.csv')
x=f.merge(l[['address','label','true_group_id','owner_id','scenario']],on='address',validate='one_to_one')
train=x[x.split=='train'].copy()
print('Python',platform.python_version(),'numpy',np.__version__,'pandas',pd.__version__)
print('Адреси:',len(x),'перекази:',len(t),'голоси:',len(v))
print('Групи Sybil:',l.true_group_id.nunique())
display(pd.crosstab(x.split,x.label).reindex(['train','validation','test']))
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':11,'axes.spines.top':False,'axes.spines.right':False})
def finish(fig,name):
    fig.tight_layout(); fig.savefig(O/name,dpi=180,bbox_inches='tight'); display(Image(filename=str(O/name))); plt.close(fig)''')
md('### 1. Баланс класів і розбиття\n20% позитивного класу задано симулятором, а не виміряно в реальній мережі.')
code('''tab=pd.crosstab(x.split,x.label).reindex(['train','validation','test'])
fig,ax=plt.subplots(figsize=(7,3.5));tab.rename(columns={0:'Незалежні',1:'Sybil'}).plot.bar(ax=ax,stacked=True,rot=0,color=['#6487a4','#cf9164']);ax.set(ylabel='Кількість адрес',xlabel='Вибірка');finish(fig,'01_balance.png')''')
md('### 2. Пропуски\nНевідоме джерело не означає спільне фінансування. Відсутність голосів — 0 для кількості, але NaN для затримок. Імпутація і маски пропусків — лише після розбиття.')
code('''missing=train[FEATURES].isna().mean().mul(100).sort_values(ascending=True)
fig,ax=plt.subplots(figsize=(7,4));missing.plot.barh(ax=ax,color='#6487a4');ax.set(xlabel='Частка пропусків, %',ylabel='Ознака');finish(fig,'02_missing.png');display(missing[missing>0])''')
md('### 3. Розподіл активності\nПорівнюємо класи лише на train. Перекриття розподілів означає, що кількість транзакцій не є достатнім правилом детекції.')
code('''fig,ax=plt.subplots(figsize=(7,3.5));bins=np.geomspace(1,260,30)
for c,name in [(0,'Незалежні'),(1,'Sybil')]:ax.hist(train.loc[train.label==c,'tx_count'],bins=bins,density=True,alpha=.55,label=name)
ax.set(xscale='log',xlabel='Кількість транзакцій (log)',ylabel='Щільність');ax.legend();finish(fig,'03_activity.png')
display(train.groupby('label').tx_count.describe())''')
md('### 4. Спільне джерело фінансування\nРозмір групи визначається за спостереженнями. Біржі/службові джерела виділяються окремо. Відомі неслужбові збіги також можуть належати незалежним адресам.')
code('''known=train[train.kind=='nonservice'];fig,ax=plt.subplots(figsize=(7,3.5));bins=np.arange(0.5,39.5,2)
for c,name in [(0,'Незалежні'),(1,'Sybil')]:ax.hist(known.loc[known.label==c,'first_source_size'],bins=bins,density=True,alpha=.55,label=name)
ax.set(xlabel='Кількість адрес з тим самим першим джерелом',ylabel='Щільність');ax.legend();finish(fig,'04_funding.png')
display(pd.crosstab(train.kind.fillna('unknown'),train.label))
print('Незалежні адреси зі спільним відомим неслужбовим джерелом:',len(known[(known.label==0)&(known.first_source_size>=2)]))''')
md('### 5. Часові характеристики голосувань\nЗатримка від початку історичної пропозиції — спостережувана ознака. Напрям поточного голосу не використовується.')
code('''fig,ax=plt.subplots(figsize=(7,3.5));
for c,name in [(0,'Незалежні'),(1,'Sybil')]:ax.hist(train.loc[train.label==c,'vote_delay_median_hours'].dropna(),bins=np.linspace(0,72,25),density=True,alpha=.55,label=name)
ax.set(xlabel='Медіанна затримка голосування, год',ylabel='Щільність');ax.legend();finish(fig,'05_vote_delay.png')''')
md('### 6. Кореляційна матриця\nSpearman на train; попарно доступні значення, без імпутації. Кореляція не доводить причинності. Сильні залежності перевіримо при виборі ознак у ЛР3.')
code('''corr=train[FEATURES].corr(method='spearman');fig,ax=plt.subplots(figsize=(8,6.4));im=ax.imshow(corr,vmin=-1,vmax=1,cmap='coolwarm');ax.set_xticks(range(len(FEATURES)),FEATURES,rotation=60,ha='right',fontsize=8);ax.set_yticks(range(len(FEATURES)),FEATURES,fontsize=8);fig.colorbar(im,ax=ax,label='ρ Спірмена',shrink=.75);finish(fig,'06_corr.png')
pairs=corr.where(np.triu(np.ones(corr.shape),1).astype(bool)).stack();print(pairs.loc[pairs.abs().idxmax()],pairs.abs().idxmax())''')
md('### 7. Викиди\nДля медіани сум використано правило 1,5 IQR на train. Викиди не видаляються автоматично: екстремальне значення може бути реальним проявом поведінки. Пороги зафіксуємо до test.')
code('''s=train.amount_median;q1,q3=s.quantile([.25,.75]);low=q1-1.5*(q3-q1);high=q3+1.5*(q3-q1);out=(s<low)|(s>high)
fig,ax=plt.subplots(figsize=(7,2.8));ax.boxplot(s,vert=False,showfliers=True);ax.set(xscale='log',xlabel='Медіана суми переказу, ETH (log)',yticks=[]);finish(fig,'07_outliers.png');print('IQR bounds',low,high,'outliers',int(out.sum()))''')
md('### 8. Розміри справжніх груп\nМітки використовуються виключно для аудиту розбиття й майбутнього оцінювання. Шум не об’єднується в одну групу.')
code('''sizes=l[l.label==1].groupby('true_group_id').size();fig,ax=plt.subplots(figsize=(7,3.3));ax.hist(sizes,bins=np.arange(.5,38.5,3),color='#6487a4',edgecolor='white');ax.set(xlabel='Адрес у справжній Sybil-групі',ylabel='Кількість груп');finish(fig,'08_group_size.png');display(sizes.describe())''')
md('### Підсумок та аудит витоку\nОзнаки є лише знімком минулих подій. ID, split, cutoff, first_source, kind не подаються як числові ознаки; kind використовується для масок/правила службових джерел, raw IDs — для графових зв’язків. Справжній власник, група, сценарій, label — лише окремий файл міток. Не оптимізуємо поріг на test.')
code('''summary={'addresses':len(x),'sybil':int(x.label.sum()),'transfers':len(t),'votes':len(v),'groups':int(len(sizes)),'group_min':int(sizes.min()),'group_max':int(sizes.max()),'train_missing_percent':missing[missing>0].to_dict(),'train_median_tx':train.groupby('label').tx_count.median().to_dict(),'train_nonservice_shared_honest':int(len(known[(known.label==0)&(known.first_source_size>=2)])),'train_unknown_funding':int(train.first_source.isna().sum()),'train_service_funding':int((train.kind=='service').sum()),'train_no_votes':int((train.vote_count==0).sum()),'train_outliers_amount':int(out.sum()),'outlier_upper_eth':float(high),'strongest_spearman_pair':list(pairs.abs().idxmax()),'strongest_spearman':float(pairs.loc[pairs.abs().idxmax()]),'split_counts':tab.to_dict(),'features':FEATURES}
(O/'synthetic_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');display(summary)''')
md('### Snapshot: окремий аналіз реальних голосувань\nЗапустіть `python scripts/fetch_snapshot.py` у LR1. Якщо файли відсутні — не замінюємо їх синтетичними. Дані не містять міток Sybil чи джерел фінансування, тому не обчислюємо precision/recall/F1. Порівнювати різні DAO за абсолютною vp некоректно без нормалізації.')
code('''sd=ROOT/'data'/'snapshot'
if (sd/'manifest.json').exists():
    sm=json.loads((sd/'manifest.json').read_text())
    for name,digest in sm['files'].items():assert hashlib.sha256((sd/name).read_bytes()).hexdigest()==digest
    sv=pd.read_csv(sd/'votes.csv');assert len(sv)==sm['valid_votes'];display(sm)
    r=sv.groupby('address').agg(vote_count=('proposal_id','nunique'),delay_median_hours=('delay_hours','median'))
    fig,ax=plt.subplots(figsize=(7,3.4));r.vote_count.value_counts().sort_index().plot.bar(ax=ax,color='#6487a4');ax.set(xlabel='Пропозицій на адресу',ylabel='Кількість адрес');finish(fig,'09_snapshot_participation.png')
    fig,ax=plt.subplots(figsize=(7,3.4));ax.hist(r.delay_median_hours,bins=30,color='#6487a4');ax.set(xlabel='Медіанна затримка, год',ylabel='Кількість адрес');finish(fig,'10_snapshot_delay.png')
    display(r.describe());(O/'snapshot_summary.json').write_text(json.dumps({**sm,'median_votes_per_address':float(r.vote_count.median()),'median_address_delay_hours':float(r.delay_median_hours.median())},ensure_ascii=False,indent=2),encoding='utf-8')
else:
    print('Snapshot не завантажено: фактичних метрик немає. Запустіть fetch_snapshot.py та повторіть виконання ноутбука.')''')
md('### План валідації\nTrain: імпутація, StandardScaler для LR та поведінкової відстані; RF без обов’язкового масштабування. Validation: вибір гіперпараметрів, τ і масштабу відстані; пріоритет precision ≥ 0,85. Test: один остаточний порівняльний прогін baseline/LR/RF та DBSCAN/HDBSCAN. Precision, recall, F1, PR-AUC (average precision), pairwise F1; час CPU на 5000 адрес — окремий експеримент ЛР4. Жодна з метрик якості ще не вимірювалася.')
p=root/'notebooks'/'01_eda.ipynb';n.write(nb,p)
NotebookClient(nb,timeout=180,resources={'metadata':{'path':str(root)}}).execute();n.write(nb,p)
print('Executed',p)
