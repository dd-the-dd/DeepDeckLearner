# ruff: noqa: E401, E501, E701, E702, E731, E741, B007
# mypy: ignore-errors
"""The turns after a move, played out (Playbook v5, `net_tree.py`): a stack, priority to each player in turn,
counterspells on counterspells, and choices made without seeing the other hand.

EXPERIMENT, carried over from the research folder as it was measured there (its comments are in French). Only what
the agent calls is typed; still to be rewritten in the project's style.

A spell of the net is cut in two (`TurnTree.coupe`): what is paid as it is announced, and what it does when it
resolves. In between, the other player may answer (`parole`), and so on until both pass."""
from __future__ import annotations

from dataclasses import replace
from math import ceil, comb
from operator import eq, ge, gt, le, lt
from random import Random
from typing import Any
from zlib import crc32

from .cast_profile import matches, parse_cost
from .mover import GENERIC_FIRST
from .petri import STEPS, Transition, const, phase_place
from .petri_net import Lin, _bind_arcs
from .petri_zones import BATTLEFIELD_ZONES
from .relevant_numbers import Watch, order
from .repeated_process import passes_again
from .scenarios import PLAYS
from .search import Step, marking_key
from .win_share import ATTACKS, NO_LANDMARKS, put_off

REQUESTS=("drawReq:","lookReq:","digReq:","exileReq:","giveReq:","againReq:")   # ce qui attend une carte de la bibliotheque, ou un choix que les etapes ne disent pas


class Possibles:
    """Ce qu'un joueur peut jouer a une position, lu coup par coup: ce qui est lu le reste quand le temps s'arrete, et la suite
    reprend la. Seules les transitions jouables (`PLAYS`) dont les jetons sont la sont essayees; une facon de chaque carte
    d'abord (`premiers` coups), puis ses autres facons. D'un nombre choisi (un X), ceux qui changent quelque chose ici, lus a
    partir de ce que le coup vise (`relevant_numbers`): les `utiles` premiers coups; les autres nombres viennent apres tout."""
    def __init__(s,net,mover,m,taxes=()):
        s.net=net; s.mover=mover; s.m=m; s.lus=[]; pool,ici=mover._pool(m,None,True); ids={t.id for t in pool}; rang={}; L=[]
        for t in pool:
            if t.kind not in PLAYS or t.id in net.aimless or not mover.needs.get(t.id,frozenset())<=ici: continue
            if t.provenance.get("genericFirst") and str(t.id).rsplit(GENERIC_FIRST,1)[0] in ids: continue   # un autre paiement du meme coup
            L.append(t)
        for t in L: rang.setdefault((t.kind,t.card or t.id),t)
        s.suite=list(rang.values()); s.premiers=len(s.suite); s.reste=L; s.taxes=taxes; s.utiles=s.premiers+(len(L)>s.premiers); s.doutes={}; s.avant=[]
    def __len__(s): return len(s.suite)+(s.reste is not None)
    def ouvre(s):
        """La suite apres les premiers coups: les nombres qui comptent, sans en payer aucun (`order`), puis les autres."""
        O=order(s.mover,s.regarde(s.net),s.m,s.reste,s.taxes); L,apres,s.doutes=O.first,O.later,O.doubts; vus={t.id for t in s.suite}; rang={}; R=[]
        for i,t in enumerate(L):
            k=(t.kind,t.card or t.id); rang[k]=rang.get(k,-1)+1; R.append((rang[k],i,t))
        R.sort(key=lambda x:x[:2]); s.suite+=[t for _,_,t in R if t.id not in vus]; s.utiles=len(s.suite)
        s.suite+=[t for t in apres if t.id not in vus]; s.reste=None; s.avant=[t for t in s.suite[:s.premiers] if t.id in s.doutes]
    def verifie(s,t):
        """Le paiement du nombre `t` laisse-t-il de quoi payer ce pour quoi il est garde? Sinon le nombre qui le fait, lu juste apres."""
        d=s.doutes.get(t.id)
        if d is None: return
        i=len(s.lus)+1; vus={x.id for x in s.suite[:s.utiles]}; plus=[x for x in d.settle(s.mover,s.m) if x.id not in vus]; ids={x.id for x in plus}
        s.suite=s.suite[:i]+plus+[x for x in s.suite[i:] if x.id not in ids]; s.utiles+=len(plus); del s.doutes[t.id]
    @staticmethod
    def regarde(net):
        """Ce que le reseau fait de lui-meme quand une place change (`Watch`), lu une fois par reseau."""
        n=len(net.transitions); vu=net.__dict__.get("_watch")
        if vu is None or vu[0]!=n: vu=net.__dict__["_watch"]=(n,Watch(net))
        return vu[1]
    def lire(s,i):
        """Les coups de la i-eme transition: [(etapes, position apres)]."""
        if i>=s.premiers and s.reste is not None: s.ouvre()
        if i>=len(s.suite): return []
        while len(s.lus)<=i:
            for t in (*s.avant,s.suite[len(s.lus)]): s.verifie(t)
            s.avant=[]
            s.lus.append([(mv,s.net.resolve_held(c) if s.net.waiting(c) else c) for mv,c in s.mover.moves(s.m,choices=[s.suite[len(s.lus)]],forced=False,greedy_only=True,larger=False)])
        return s.lus[i]


class Bras:
    """Une facon de jouer un tour jusqu'au bout: ses preferences (`TurnTree.envie`), et ce que ses parties ont gagne."""
    def __init__(s,apres: bool,vise: bool) -> None: s.apres=apres; s.vise=vise; s.gout={}; s.parties=0; s.gagnees=0


class Partie:
    """Une partie jouee tour par tour. Un tour coupe par le temps (`OutOfTime`) se rejoue depuis son debut (les tables gardent ce
    qui est lu); les tours finis restent. `ouvre()`: la position ou mon coup est joue, et l'ordre des bibliotheques."""
    def __init__(s,arbre: Any,root: Any,ouvre: Any,tours: int,tient: bool=False) -> None:
        s.arbre=arbre; s.root=root; s.ouvre=ouvre; s.tours=tours; s.tient=tient; s.m=None; s.ordre={}; s.base=None; s.qui=(); s.bouts=[]; s.finie=False; s.etapes=[]; s.ordres=[]; s.jouees=[]; s.depart=None; s.fonce: Any=None
    def avance(s) -> bool:
        """Joue un tour de plus. Rend si la partie continue."""
        if s.finie: return False
        a=s.arbre; a.root=s.root; a.tient=s.tient and not s.bouts; a.fonce=s.fonce==len(s.bouts)   # `fonce`: le tour ou je joue tout, pour gagner la
        if a.fonce: a.tente(s.fonce>0); a.passees=set(); a.arret=None; a.chemin=[]; a.suite_jouee=[]; a.hasard=False
        a.jouees=set()
        if s.m is None:
            a.base=None; m,ordre=s.ouvre(); base=a.base or a.anonymes(m)
            a.base=base; m,ordre=a.entre(m,s.root,ordre); s.m,s.ordre,s.base=m,ordre,base; s.depart=m; q=a.e.where(m)[0]; s.qui=(q,a.autre(q))*6
        a.base=s.base; q=s.qui[len(s.bouts)]
        if a.e.where(s.m)[0]!=q: s.finie=True; s.bouts=s.bouts or [s.m]; return False
        ordre={k:list(v) for k,v in s.ordre.items()}; m=a.nomme(a.tour(q,s.m,s.root,ordre))
        if a.fonce: a.fonce=False; a.apprend(a.e.result(m,"me")==1)
        a.note(s.root,m,"me"); s.ordres.append(s.ordre); s.jouees.append(a.jouees); s.m,s.ordre=m,ordre; s.bouts.append(m); k=len(s.bouts)
        s.finie=k>=s.tours or k>=len(s.qui) or a.e.result(m,"me") is not None or a.e.where(m)[0]!=s.qui[k]
        return not s.finie
    def valeurs(s) -> list[float]:
        """Ce que vaut la partie apres chaque tour fini."""
        return [put_off(s.arbre.note(s.root,m,"me"),j) for j,m in enumerate(s.bouts)]


class Suivie(Partie):
    """La partie `simple`, mais ou une carte est genee (`touche(cartes jouees)`): la meme, tour par tour, jusqu'au premier
    tour ou la carte y est jouee, ou change la note d'une position. De la elle est jouee pour vrai, la gene en place (`gene(position)`)."""
    def __init__(s,simple: Partie,touche: Any,gene: Any,ouvre: Any) -> None:
        super().__init__(simple.arbre,simple.root,ouvre,simple.tours,simple.tient); s.simple=simple; s.touche=touche; s.gene=gene
    def pareil(s,m: Any) -> bool:
        a=s.arbre; return bool(a.note(s.root,s.gene(m),"me")==a.note(s.root,m,"me"))
    def avance(s) -> bool:
        p=s.simple; k=len(s.bouts)
        if s.finie: return False
        if s.m is None:
            while len(p.bouts)<=k and not p.finie: p.avance()
            if len(p.bouts)<=k: s.finie=True; return False
            if not s.touche(p.jouees[k] if k<len(p.jouees) else ()) and all(s.pareil(m) for m in(p.bouts[k-1] if k else p.depart,p.bouts[k])):
                s.bouts.append(p.bouts[k]); s.finie=p.finie and len(p.bouts)==k+1; return not s.finie
            if k: s.m,s.ordre,s.base,s.qui=s.gene(p.bouts[k-1]),p.ordres[k],p.base,p.qui
        return super().avance()


class Depense(Partie):
    """La partie d'un coup, comparee a `garde`, la meme donne ou rien n'est joue ce tour-ci. Quand mon tour fini ne laisse que
    des cartes en moins en main et en plus au cimetiere (le mana cree est perdu), rien d'autre ne distingue les deux parties:
    c'est donc la meme, tour par tour, avec ces cartes en moins, et non une autre ou l'autre joueur choisirait autrement par
    hasard. Elle n'est jouee pour vrai qu'a partir du tour ou une carte depensee manque, ou ce cimetiere change ce qui se joue."""
    def __init__(s,garde: Partie,ouvre: Any) -> None:
        super().__init__(garde.arbre,garde.root,ouvre,garde.tours); s.garde=garde; s.ecart=None
    def difference(s) -> Any:
        """Ce que mon tour a change de plus que de ne rien jouer, s'il n'a fait que depenser des cartes; None sinon."""
        g=s.garde
        return s.perdues(s.bouts[0],g.bouts[0]) if s.ordre==(g.ordres[1] if len(g.ordres)>1 else g.ordre) else None
    @staticmethod
    def perdues(a: Any,b: Any) -> Any:
        """Ce que la position `a` a de plus que `b`, si ce ne sont que mes cartes depensees: en moins en main ou en jeu (un
        permanent sacrifie pour son mana), en plus au cimetiere, et les terrains engages pour elles."""
        d={p:v for p in {*a,*b} if (v:=a.get(p,0)-b.get(p,0))}
        for p,v in d.items():
            z,q,k=(p.split(":",2)+["",""])[:3]
            if z=="counted": continue                                                               # ce que le reseau compte pour lui-meme
            if q!="me": return None
            if z=="tapped" and v>0 and d.get(f"bf:me:{k}",0)<=-v or z in("hand","bf","perms","artifacts") and v<0 or z=="gy" and v>0: continue
            if z=="boost" and not any(x.get(f"{y}:me:{k}",0) for x in(a,b) for y in("hand",*BATTLEFIELD_ZONES)): continue
            return None
        return d if d.get("hand:me",0)<0 else None
    @staticmethod
    def degages(d: Any) -> Any:
        """La difference une fois mes terrains degages."""
        n=dict(d)
        for p,v in d.items():
            if p.startswith("tapped:me:"): n["bf:me:"+p.split(":",2)[2]]+=v; del n[p]
        return {p:v for p,v in n.items() if v}
    def gene(s,m: Any,d: Any) -> Any:
        n=dict(m)
        for p,v in d.items(): n[p]=n.get(p,0)+v
        return {p:v for p,v in n.items() if v}
    def pareil(s,k: int) -> Any:
        """La position apres le tour k de `garde`, les cartes depensees en moins; None: elles y comptent."""
        g=s.garde; avant,apres=g.bouts[k-1],g.bouts[k]; d=s.ecart
        if k>1 or g.qui[k]=="me": d=s.degages(d)
        elif d!=s.degages(d) and any(apres.get(p,0)!=v for p,v in avant.items() if p.startswith(("hand:me","tapped:me:","bf:me:"))): return None
        if any(avant.get(p,0)+v<0 or apres.get(p,0)+v<0 for p,v in d.items() if v<0): return None
        if g.qui[k]=="me" and apres.get("hand:me",0)>=7: return None                              # une carte defaussee en fin de tour
        if any(s.arbre.sert(x,s.gene(x,d),[p for p in d if p.startswith(("gy:","perms:","artifacts:"))]) for x in (avant,apres)): return None
        return s.gene(apres,d)
    def avance(s) -> bool:
        g=s.garde; k=len(s.bouts)
        if s.finie: return False
        if k and s.ecart:
            while len(g.bouts)<=k and not g.finie: g.avance()
            n=s.pareil(k) if len(g.bouts)>k else None
            if n is not None:
                s.bouts.append(n); s.jouees.append(g.jouees[k]); s.finie=g.finie and len(g.bouts)==k+1; return not s.finie
            s.m,s.ordre,s.base,s.ecart=s.bouts[k-1],{q:list(v) for q,v in (g.ordres[k] if len(g.ordres)>k else g.ordre).items()},g.base,None
        suite=super().avance()
        if not k and suite:
            while not g.bouts and not g.finie: g.avance()
            if g.bouts and s.qui==g.qui: s.ecart=s.difference()
        return suite


class _Base:
    def __init__(s,e,compte): s.e=e; s.vus={}; s.compte_de=None; s.tient=False; s.net=e.net; s.c=compte; s.notes={}; s.coups={}; s.trace=None; s.coince=None; s.base=None; s.dus=[t for t in s.net.transitions.values() if (t.kind in('delve','discard','putBack') or t.provenance.get('owes') or t.provenance.get('edict') or t.kind=='trigger' and t.provenance.get('request')) and not t.urgent]; s.attentes={p for t in s.dus for p,_ in t.inputs if p in(t.provenance.get('owes'),t.provenance.get('request')) or p.startswith('edict:')}; s.tirs=[t for t in s.net.transitions.values() if t.kind=='draw' and not {'digs','gives','exiles'}&set(t.provenance)]; s.legendes=[t for t in s.dus if t.provenance.get("legend")]; s.exils=s.carte_exils(); s.encore={t.provenance["again"]["request"]:(t,s.net.transitions[t.id[:-3]+"no"]) for t in s.net.transitions.values() if t.provenance.get("passes")}; s.fouilles=s.carte_fouilles(); s.dons,s.offertes=s.carte_dons()
    fonce=False   # mon tour joue jusqu'au bout (`TurnTree.fougue`)
    jouees: set[Any]=set()   # les cartes jouees (sorts, capacites activees) dans le tour en cours (`Partie.jouees`)
    root: Any={}   # la position d'ou les parts se comptent (posee par `suite` et `Partie`)
    noms: dict[tuple[str,str],str]={}   # (joueur, carte) -> la place du nom que cette carte choisit si elle entre plus tard
    def nomme(s,m: Any) -> Any:
        """Une carte entree ce tour-ci sans nom prend celui qu'elle aurait choisi (`noms`)."""
        for (q,c),place in s.noms.items():
            n=sum(m.get(f"{z}:{q}:{c}",0) for z in BATTLEFIELD_ZONES)
            if n>sum(v for p,v in m.items() if p.startswith(f"named:{q}:{c}:")): m={**m,place:m.get(place,0)+1}
        return m
    def note(s,root: Any,m: Any,q: str) -> float:
        k=marking_key(m)
        if k not in s.notes: m=s.garde(root,m); s.notes[k]=s.e.signed(s.racine(root,m),m,"me")
        return s.notes[k] if q=="me" else -s.notes[k]
    def garde(s,root: Any,m: Any) -> Any:
        """La regle des legendaires laisse un choix (`legend_rule`): qui les controle garde la copie qui lui vaut le plus."""
        return s.e.legend_kept(root,m) if s.legendes else m
    def racine(s,root,m):
        """D'ou les parts se comptent: la vie que chacun a payee et les cartes qu'il a pigees sont de son fait,
        pas un progres de l'autre (`WinShare.invested`); elles pesent par ce qu'il lui reste a perdre."""
        r=root
        for q in("me","opponent"):
            vie,pige=m.get(f"paid:{q}",0),m.get(f"drew:{q}",0)
            if not vie and not pige: continue
            if r is root: r=dict(root)
            for p,b in s.e.routes.get(q,()):
                if p==f"lifeLost:{q}": r[p]=r.get(p,0)+vie
                elif p in s.e._drawn[q] and s.e._outlasts(m,p,b): r[p]=r.get(p,0)+pige
        return r
    @staticmethod
    def sien(q: str,avant: Any,apres: Any,plus: Any=None) -> Any:
        """`apres`, ou la vie que q vient de perdre par son propre coup est notee comme payee."""
        v=apres.get(f"lifeLost:{q}",0)-avant.get(f"lifeLost:{q}",0)
        if plus is not None: v=min(v,plus)
        return {**apres,f"paid:{q}":apres.get(f"paid:{q}",0)+v} if v>0 else apres
    def tire(s,m,q,ordre):
        n=s.une_pioche(m,q,ordre)
        return n if n is None else {**n,f"drew:{q}":n.get(f"drew:{q}",0)+1}
    def une_pioche(s,m,q,ordre):
        """La carte suivante de l'ordre tire; sans transition de pioche a son nom, une carte que le reseau ne connait pas."""
        L=ordre[q]; i=next((i for i,c in enumerate(L) if m.get(f"lib:{q}:{c}",0)>=1),None); c=L[i] if i is not None else None
        d=s.net.transitions.get(f"draw:{q}:{c}")
        if d is not None and s.net.enabled(m,d): ordre[q]=L[i+1:]; return s.net.settle(s.net.fire(m,d))
        d=next((d for d in s.tirs if d.side==q and s.net.enabled(m,d)),None)
        if d is None and m.get(f"lib:{q}",0)>=1: return None
        if d is None:                                               # une pioche dans une bibliotheque vide: q a perdu
            n=s.net.settle({**m,f"libOut:{q}":max(m.get(f"libOut:{q}",0),m.get(f"libSize:{q}",0))})
            return {p:v for p,v in n.items() if p!=f"drawReq:{q}"}
        if d.provenance.get("knownTop"): return s.net.settle(s.net.fire(m,d))   # celle du dessus, qu'il connait
        if c is not None: ordre[q]=L[i+1:]
        x=dict(s.net.fire(m,d)); s.c["pioches inconnues"]+=1
        if d.card:
            x[f"hand:{q}:{d.card}"]-=1; x[f"lib:{q}:{d.card}"]=x.get(f"lib:{q}:{d.card}",0)+1
            if c is not None: x[f"lib:{q}:{c}"]=x.get(f"lib:{q}:{c}",0)-1
        return s.net.settle({k:v for k,v in x.items() if v})
    def tenue(s,m,q,c):
        """La position si q tenait c en main."""
        return s.note(s.root,{**m,f"hand:{q}":m.get(f"hand:{q}",0)+1,f"hand:{q}:{c}":m.get(f"hand:{q}:{c}",0)+1},q)
    def moyenne(s,m,q,noms):
        """La position apres une carte au hasard parmi `noms`, chacune selon ses exemplaires."""
        return sum(n*s.tenue(m,q,c) for c,n in noms.items())/sum(noms.values())
    def regarde(s,m,ordre):
        """Surveiller ou regarder: q voit les cartes du dessus et garde celles qui valent, piochees, au moins la carte moyenne
        du reste (l'effet de la carte au cimetiere compte); la meilleure au-dessus. None: rien a regarder maintenant."""
        for r in sorted(p for p,v in m.items() if p.startswith("lookReq:") and v>=1):
            _,q,sorte,quand=r.split(":"); base=f"look:{q}:{sorte}:{quand}"; garde=s.net.transitions[f"{base}:keep"]
            if not s.net.enabled(m,garde): continue
            if sorte.startswith("order"): return s.remet(m,garde,q,int(m[r]),sorte!="order",ordre)
            loin=s.net.transitions[f"{base}:away"]
            s.c["cartes regardees"]+=1
            if m.get(f"known:{q}",0)>=1 or not ordre[q]:
                return max((s.net.settle(s.net.fire(m,t)) for t in(garde,loin)),key=lambda x:s.note(s.root,x,q))
            L=ordre[q]; reste={}; vues=[]
            for i,c in enumerate(L):
                if len(vues)>=int(m[r]): break
                n=reste.setdefault(c,m.get(f"lib:{q}:{c}",0))
                if n>=1: reste[c]=n-1; vues.append(i)
            if not vues: return s.net.settle(s.net.fire(m,garde))
            fini={**m,r:0}; noms={c:n for p,n in m.items() if n>=1 and p.startswith(f"lib:{q}:") for c in[p.split(":",2)[2]]}
            sec=s.moyenne(fini,q,noms) if sorte=="scry" else 0; bons=[]; jetes=[]
            for i in vues:
                c=L[i]; v=s.tenue(fini,q,c)
                autre=sec if sorte=="scry" else s.moyenne({**fini,f"gy:{q}":m.get(f"gy:{q}",0)+1,f"gy:{q}:{c}":m.get(f"gy:{q}:{c}",0)+1},q,noms)
                if v>=autre: bons.append((v,i))
                else: jetes.append(i)
            n=m
            for i in jetes:
                c=L[i]; avant=n.get(f"gy:{q}:{c}",0); n=dict(s.net.fire(n,loin))
                if sorte=="surveil" and n.get(f"gy:{q}:{c}",0)<=avant: n[f"gy:{q}:{c}"]=avant+1; n[f"lib:{q}:{c}"]=n.get(f"lib:{q}:{c}",0)-1
            ordre[q]=[L[i] for _,i in sorted(bons,key=lambda x:(-x[0],x[1]))]+[c for i,c in enumerate(L) if i not in vues]+([L[i] for i in jetes] if sorte=="scry" else [])
            n={k:v for k,v in n.items() if v}
            return s.net.settle(s.net.fire(n,garde) if n.get(r,0)>=1 and s.net.enabled(n,garde) else {k:v for k,v in n.items() if k!=r})
        return None
    def remet(s,m,garde,q,combien,brasse,ordre):
        """Remettre les cartes vues dans l'ordre voulu, la meilleure au-dessus; si elle vaut moins que la carte moyenne et
        qu'il peut brasser, il brasse (les cartes vues ne sont plus attendues)."""
        fini=dict(s.net.settle(s.net.fire(m,garde))); s.c["cartes regardees"]+=1
        L=ordre[q]; reste={}; vues=[]
        for i,c in enumerate(L):
            if len(vues)>=combien: break
            n=reste.setdefault(c,m.get(f"lib:{q}:{c}",0))
            if n>=1: reste[c]=n-1; vues.append(i)
        if not vues or m.get(f"known:{q}",0)>=1: return fini
        rang=sorted(vues,key=lambda i:(-s.tenue(fini,q,L[i]),i)); suite=[c for i,c in enumerate(L) if i not in vues]
        noms={c:n for p,n in m.items() if n>=1 and p.startswith(f"lib:{q}:") for c in[p.split(":",2)[2]]}
        ordre[q]=suite+[L[i] for i in rang] if brasse and s.tenue(fini,q,L[rang[0]])<s.moyenne(fini,q,noms) else [L[i] for i in rang]+suite
        return fini
    def carte_fouilles(s) -> Any:
        """Les fouilles du reseau (`dig_requests`): cle -> prise -> carte (None: aucune) -> transition."""
        F: Any={}
        for t in s.net.transitions.values():
            if t.kind=="draw" and t.provenance.get("digs") and not t.id.endswith(":unknown"):
                F.setdefault(t.provenance["digs"],{}).setdefault(t.provenance["take"],{})[t.provenance["takes"]]=t
        return F
    def fouille(s,m,ordre):
        """Regarder N cartes et en prendre: les N du dessus de l'ordre joue (celles qu'il connait d'abord), la meilleure de
        chaque choix, le reste au fond ou au cimetiere. None: rien a fouiller."""
        cle=next((p.split(":",1)[1].rsplit(":",1)[0] for p,v in m.items() if v>=1 and p.startswith("digReq:")),None)
        if cle is None: return None
        q=cle.split(":",1)[0]; prises=s.fouilles.get(cle,{}); une=next(t for j in prises.values() for t in j.values()); s.c["fouilles"]+=1
        L=ordre[q]; reste={}; vues=[]; combien=int(m.get(f"digLeft:{cle}",0))
        for prof in range(1,combien+1):
            c=next((p.split(":",3)[3] for p,v in m.items() if v>=1 and p.startswith(f"top:{q}:{prof}:")),None)
            if c is None: break
            vues.append((None,c)); reste[c]=reste.get(c,m.get(f"lib:{q}:{c}",0))-1
        for i,c in enumerate(L):
            if len(vues)>=combien: break
            n=reste.setdefault(c,m.get(f"lib:{q}:{c}",0))
            if n>=1: reste[c]=n-1; vues.append((i,c))
        n=dict(m); prises_ici=[]
        for j in sorted(prises):
            r=f"digReq:{cle}:{j}"
            while n.get(r,0)>=1:
                O=[]
                for v in vues:
                    t=prises[j].get(v[1])
                    if v in prises_ici or t is None or not s.net.enabled(n,t): continue
                    x=s.net.fire(n,t)
                    if t.provenance.get("holds"): O.append((s.tenue(x,q,v[1]),v[1],v[0] or -1,v,x)); continue
                    O.append((s.note(s.root,{k:w for k,w in x.items() if not k.startswith(("digReq:","digLeft:"))},q),v[1],v[0] or -1,v,x))
                if not O: n[r]=0; break
                b=max(O,key=lambda o:o[:3]); prises_ici.append(b[3]); n=dict(b[4])
        autres=[v for v in vues if v not in prises_ici]
        for _,c in autres:
            if une.provenance["rest"]!="graveyard": continue
            for p,d in((f"lib:{q}",-1),(f"lib:{q}:{c}",-1),(f"gy:{q}",1),(f"gy:{q}:{c}",1),(f"libOut:{q}",1)): n[p]=n.get(p,0)+d
        if une.provenance["rest"]=="top": return s.net.settle({k:v for k,v in n.items() if v and not k.startswith(f"digLeft:{cle}")})
        prises_i={i for i,_ in vues}; ordre[q]=[c for i,c in enumerate(L) if i not in prises_i]+([c for _,c in autres] if une.provenance["rest"]=="bottom" else [])
        return s.net.settle({k:v for k,v in n.items() if v and k!=f"known:{q}" and not k.startswith((f"digLeft:{cle}",f"top:{q}:"))})
    def donne(s,m,ordre):
        """Une carte donnee a lancer sans payer (`given_casts`): la premiere de l'ordre que le filtre accepte (cascade), ou
        une du cimetiere au hasard; puis lancee ou laissee, au mieux. None: rien de tel n'attend."""
        r=next((p for p,v in m.items() if v>=1 and p.startswith(("given:","givenAway:","givenKept:","givenReady:","copied:")) and p.count(":")>=2),None)
        if r is not None:
            q=r.split(":")[1]; L=[]
            for t in s.offertes.get(r,()):
                if not s.net.enabled(m,t): continue
                c=s.net.settle(s.net.fire(m,t))
                if s.net.waiting(c): c=s.net.resolve_held(c)
                L.append(((t.kind=="cast",s.elan(m,c,q)+s.envie(t.id)) if s.fonce else s.note(s.root,c,q),t.kind=="cast",t.id,c))
            s.c["cartes donnees"]+=1
            return max(L,key=lambda x:x[:3])[3] if L else None
        r=next((p for p,v in m.items() if v>=1 and p in s.dons),None)
        if r is None: return None
        T=s.dons[r]; une=next(iter(T.values())); q=une.side
        if une.provenance["source"]=="random":
            L=[c for c in sorted(T) for _ in range(int(m.get(f"gy:{q}:{c}",0)))]
            if not L: return s.net.settle({**m,r:0})
            return s.net.settle(s.net.fire(m,T[L[crc32("|".join([*ordre[q],str(m[r]),*L]).encode())%len(L)]]))
        L=ordre[q]; reste={}; vues=[]; n=dict(m); fond=une.provenance["rest"]=="bottom"
        dessus=[p.split(":",3)[3] for k in range(1,9) for p,v in m.items() if v>=1 and p.startswith(f"top:{q}:{k}:")]
        trouve=None
        for i,c in [*((None,c) for c in dessus),*enumerate(L)]:
            k=reste.setdefault(c,m.get(f"lib:{q}:{c}",0))
            if k<1: continue
            reste[c]=k-1; vues.append((i,c))
            if c in T: trouve=c; break
        passees=[c for _,c in(vues[:-1] if trouve else vues)]; pris={i for i,_ in vues}
        n=dict(s.net.fire(n,T[trouve])) if trouve else {**n,r:0}
        for c in passees if not fond else ():
            for p,d in((f"lib:{q}",-1),(f"lib:{q}:{c}",-1),(f"exile:{q}",1),(f"libOut:{q}",1)): n[p]=n.get(p,0)+d
        ordre[q]=[c for i,c in enumerate(L) if i not in pris]+(passees if fond else [])
        return s.net.settle({k:v for k,v in n.items() if v and k!=f"known:{q}" and not k.startswith(f"top:{q}:")})
    def carte_exils(s) -> Any:
        """Les demandes d'exiler le dessus de la bibliotheque pour y jouer (`play_exiled`): place -> ses transitions."""
        D: Any={}
        for t in s.net.transitions.values():
            if t.kind=="draw" and t.provenance.get("exiles"): D.setdefault(t.provenance["exiles"],[]).append(t)
        return D
    def exile(s,m,ordre):
        """La carte du dessus exilee, jouable de la. None: rien de tel n'est demande."""
        r=next((r for r in s.exils if m.get(r,0)>=1),None)
        if r is None: return None
        q=r.split(":")[1]; L=ordre[q]; T=[t for t in s.exils[r] if s.net.enabled(m,t)]
        d=next((t for t in T if t.provenance.get("knownTop")),None)
        if d is not None: return s.net.settle(s.net.fire(m,d))
        i=next((i for i,c in enumerate(L) if m.get(f"lib:{q}:{c}",0)>=1),None)
        if i is None: return s.net.settle({**m,r:0})
        c=L[i]; ordre[q]=L[i+1:]; d=next((t for t in T if t.card==c),None); s.c["cartes exilees"]+=1
        return s.net.settle(s.net.fire(m,d) if d is not None else {**m,r:m[r]-1})
    def carte_dons(s) -> Any:
        """(les demandes tirees au sort: place -> carte -> transition; les cartes offertes: place -> ses transitions)."""
        D: Any={}; O: Any={}
        for t in s.net.transitions.values():
            if t.kind=="draw" and t.provenance.get("gives"): D.setdefault(t.provenance["gives"],{})[t.provenance["given"]]=t
            elif t.id not in s.net.aimless:
                for p,_ in t.inputs:
                    if p.startswith(("given:","givenAway:","givenKept:","givenReady:","copied:")) and p.count(":")>=2: O.setdefault(p,[]).append(t)
        return D,O
    def anonymes(s,m):
        """Par joueur, les cartes parties de sa bibliotheque sans que le reseau les nomme, et celles de son cimetiere sans nom."""
        T={}
        for p,v in m.items():
            z,_,r=p.partition(":")
            if z in("lib","gy"):
                q,_,c=r.partition(":")
                if q in s.net.players: T[z,q]=T.get((z,q),0)+(v if c else -v)
        return {q:(T.get(("lib",q),0),-T.get(("gy",q),0)) for q in s.net.players}
    def meule(s,m,ordre):
        """Les cartes qu'une meule vient de mettre au cimetiere: celles du dessus de cet ordre, par leur nom, et ce
        que leur arrivee declenche (`net.arrivals`)."""
        if s.base is None: return m
        for q,(parties,tas) in s.anonymes(m).items():
            k=int(min(parties-s.base[q][0],tas-s.base[q][1]))
            if k<1: continue
            n=dict(m)
            for _ in range(k):
                L=ordre[q]; i=next((i for i,c in enumerate(L) if n.get(f"lib:{q}:{c}",0)>=1),None)
                if i is None: break
                c=L[i]; ordre[q]=L[i+1:]; s.c["cartes meulees"]+=1
                if s.encore: ordre[f"meulees:{q}"]=[*ordre.get(f"meulees:{q}",()),c]
                n[f"lib:{q}:{c}"]-=1; n[f"gy:{q}:{c}"]=n.get(f"gy:{q}:{c}",0)+1
                for p,w,zone in s.net.arrivals.get((q,c),()):
                    if zone!="battlefield": n[p]=n.get(p,0)+w.value(n)
            m=s.net.settle({p:v for p,v in n.items() if v})
        return m
    def recommence(s,m: Any,ordre: Any) -> Any:
        """Un procede qui peut recommencer (`againReq:`): selon les cartes qu'il vient de meuler, par leur nom. Une carte que
        l'ordre ne nomme pas ne le fait pas recommencer."""
        for r,(oui,non) in s.encore.items():
            if m.get(r,0)<1 or not s.net.enabled(m,non): continue
            a=oui.provenance["again"]; cle=f"meulees:{a['of']}"; vues=ordre.get(cle,[])[-a["count"]:]; ordre[cle]=[]
            encore=passes_again(vues,a) and s.net.enabled(m,oui); s.c["procedes recommences"]+=encore
            return s.net.settle(s.net.fire(m,oui if encore else non))
        return None
    def pioche(s,m: Any,ordre: Any) -> Any:
        """Les pioches et les capacites declenchees en attente. Chacun choisit la facon qui monte le plus sa note."""
        fois=demandes=0
        while fois<40+6*demandes:                                   # plus il en est demande a la fois (les copies d'un storm), plus il y en a a faire
            fois+=1; demandes=max(demandes,sum(v for p,v in m.items() if p.startswith(("giveReq:","drawReq:","exileReq:"))))
            m=s.garde(s.root,m)
            m=s.meule(m,ordre)
            if s.encore:
                n=s.recommence(m,ordre)
                if n is not None: m=n; fois-=1; continue              # une bibliotheque finit toujours par se vider
            if any(p.startswith("lookReq:") and v>=1 for p,v in m.items()):
                n=s.regarde(m,ordre)
                if n is not None: m=n; continue
            n=s.fouille(m,ordre)
            # les cartes qu'un sort vient de demander arrivent avant que la copie suivante en donne un a lancer
            if n is None and s.exils: n=s.exile(m,ordre)
            if n is None and s.dons:
                q=next((q for q in("me","opponent") if m.get(f"drawReq:{q}",0)>=1),None); n=s.tire(m,q,ordre) if q else None
            if n is None and (s.dons or s.offertes): n=s.donne(m,ordre)
            if n is not None: m=n; continue
            q=next((q for q in("me","opponent") if m.get(f"drawReq:{q}",0)>=1),None)
            if q:
                n=s.tire(m,q,ordre)
                if n is not None: m=n; continue
            fait=False
            for q in("me","opponent"):
                if not any(p.startswith(f"trig:{q}:") and v>=1 for p,v in m.items()): continue
                L=[]
                for mv,c in s.e.seat(q).all_my_moves.moves(m,greedy_only=True):
                    t=s.net.transitions[mv[-1].transition]
                    if t.kind!="trigger" and not t.provenance.get("countersTrigger"): continue
                    if s.net.waiting(c): c=s.net.resolve_held(c)
                    L.append((s.note(s.root,c,q),mv[-1].transition,c))
                if L: b=max(L,key=lambda x:x[:2]); m=b[2]; fait=True; s.c["capacites"]+=1; break
            if not fait:
                L=[(s.note(s.root,c,t.side or q0),t.id,c) for q0 in("me",) for t in s.dus if s.net.enabled(m,t) for c in[s.net.settle(s.net.fire(m,t))]] if any((p in s.attentes or p.startswith(("delveReq","discardReq","putBackReq","owed:","untapOwed:"))) and v>=1 for p,v in m.items()) else []
                if not L: return m
                m=max(L,key=lambda x:x[:2])[2]
        return m
    def passe(s,m):
        t=s.passage(m); return s.net.settle(s.net.fire(m,t)) if t is not None else None
    def passage(s,m):
        here=[t for p,v in m.items() if v>0 and p in s.e._in_step for t in s.e._in_step[p]]+list(s.e._in_step.get(None,()))
        here=[t for t in here if t.kind!="draw" and s.net.enabled(m,t)]
        return min(here,key=lambda t:s.e._order[t.id]) if here else None
    def tour(s,q,m,root,ordre):
        """Le tour de q en entier. Rend la position au debut du tour suivant."""
        e=s.e; joues=0; seat=e.seat(q)
        for _ in range(60):
            e.check()
            if e.result(m,"me") is not None: return m
            o,i=e.where(m)
            if o!=q: return m
            m=s.pioche(m,ordre)
            if e.result(m,"me") is not None: return m
            if STEPS[i] in("main1","main2") and joues<5:
                k=marking_key(m); L=s.coups.get(k)
                if L is None:
                    L=[]
                    for mv,c in seat.all_my_moves.moves(m,greedy_only=True):
                        t=s.net.transitions[mv[-1].transition]
                        if t.kind not in PLAYS or mv[-1].transition in s.net.aimless: continue
                        if s.net.waiting(c): c=s.net.resolve_held(c)
                        L.append((s.note(root,c,q)+(.02 if t.kind=="land" else 0),mv[-1].transition,c))
                    s.coups[k]=L; s.c["positions"]+=1; s.c["coups"]+=len(L)
                b=max(L,key=lambda x:(x[0],x[1]),default=None)
                if b and b[0]>s.note(root,m,q)+.001: joues+=1; s.trace is not None and s.trace.append((q,b[1],round(b[0],3))); m=s.pioche(b[2],ordre); continue
                if STEPS[i]=="main2": joues=9
            if i==ATTACKS:
                p=s.net.transitions.get(f"pass:{q}:declareAttackers"); O=[]
                if p is not None and s.net.enabled(m,p): O.append(s.net.settle(s.net.fire(m,p)))
                a=seat.all_out_attack(m)
                if a: O.append(a[1])
                if O:
                    m=max((s.combat(q,x,root,ordre) for x in O),key=lambda z:s.note(root,z,q)); continue
            n=s.passe(m)
            if n is None:
                s.c['bloque '+q+' '+STEPS[i]]+=1; s.coince=m; return m
            m=n
        return m
    def combat(s,q,m,root,ordre):
        """Blocs naturels, le meilleur pour le defenseur, joue jusqu'a la fin du combat."""
        e=s.e; seat=e.seat(q); B=[m]
        if any(p.startswith(f"atk:{q}:") and v>0 for p,v in m.items()): 
            B+=[x for _,x in seat._natural_block_sets(m,NO_LANDMARKS,seat._blocks)]
        F=[]
        for x in B:
            z,_=e.fight(q,x,s.racine(root,x)); F.append(z)
        return F[0] if len(F)==1 else min(F,key=lambda z:s.note(root,z,q))
    def depart(s,l): return l.position
    def suite(s,line,root,tirage,tours):
        """De la fin de mon coup (attaque declaree) jusqu'a la fin du dernier tour."""
        s.root=root; m=dict(line); cartes,ordre=tirage; ordre={k:list(v) for k,v in ordre.items()}
        for p,n in cartes.items(): m[p]=m.get(p,0)+n
        m=s.pioche(m,ordre)
        o,i=s.e.where(m); T=1; s.notes.clear() if len(s.notes)>20000 else None
        if o=="me" and i>=ATTACKS: m=s.combat("me",m,root,ordre)
        for q in ("me","opponent")*4:
            if tours < T: break
            if s.e.where(m)[0]!=q: break
            m=s.tour(q,m,root,ordre); T+=1
            if s.e.result(m,"me") is not None: break
        return put_off(s.note(root,m,"me"),max(0,T-2)),T-1

def noeuds(n,k):
    if isinstance(n,dict):
        if n.get("kind") in k: yield n
        for v in n.values(): yield from noeuds(v,k)
    elif isinstance(n,list):
        for v in n: yield from noeuds(v,k)
INFINI=float("inf")
class Repliques:
    """Les lancements d'un sort par nombre de copies payees, sans maximum: chacun est fait quand on le demande. Qui les lit s'arrete au
    premier que le mana ne paie pas; chacun coute au moins un mana de plus que le precedent, donc il y en a un."""
    def __init__(s,t: Any,une_de_plus: Any) -> None: s.faits=[t]; s.une_de_plus=une_de_plus
    def __getitem__(s,n: int) -> Any:
        while len(s.faits)<=n: s.faits.append(s.une_de_plus(len(s.faits)))
        return s.faits[n]
    def __iter__(s) -> Any:
        n=0
        while True: yield s[n]; n+=1
COMPARE={">=":ge,">":gt,"<=":le,"<":lt,"==":eq}
def contresort(c):
    """Lu dans les regles de la carte: ce qu'elle peut contrer, la taxe, les couts de remplacement. None: pas un contresort lance de la main."""
    if "Instant" not in str(c.get("typeLine")): return None
    for r in c.get("rules") or []:
        if r.get("kind")!="spellAbility" or not list(noeuds(r.get("effects"),("counterSpell","counterStackObject"))): continue
        w=[(d.get("candidates") or {}) for d in noeuds(r,("chooseTargets",)) if (d.get("candidates") or {}).get("kind") in("spells","stackItems")]
        taxe=None
        for p in noeuds(r,("tryPayCost",)):
            q=str((p.get("cost") or {}).get("manaCost") or ""); taxe=int(q.strip("{}")) if q.strip("{}").isdigit() else 1
        alt=[a["ability"] for a in c["rules"] if (a.get("ability") or {}).get("kind")=="alternativeCost"]
        return dict(ou=w[0].get("where") if w else None,pile=bool(w) and w[0].get("kind")=="stackItems",taxe=taxe,alt=alt)
def filtre(card,w):
    """`matches` du projet, plus les trois tests de pile dont ces cartes ont besoin."""
    k=(w or {}).get("kind")
    if not w or k=="isSpell": return True
    if k=="isColorless": return not any(x in str(card.get("manaCost")) for x in "WUBRG")
    if k in("isTriggeredAbility","isActivatedAbility"): return False
    if k=="or": return any(filtre(card,x) for x in w["operands"])
    if k=="and": return all(filtre(card,x) for x in w["operands"])
    if k=="not": return not filtre(card,w["operand"])
    return matches(card,w)
def capacite(genre: str,w: Any) -> bool:
    """Ce filtre d'objets de pile laisse-t-il viser une capacite de ce genre ("trigger", "activate")? Un test qu'on ne lit pas: non."""
    k=(w or {}).get("kind")
    if not w: return True
    if k=="isTriggeredAbility": return genre=="trigger"
    if k=="isActivatedAbility": return genre=="activate"
    if k=="or": return any(capacite(genre,x) for x in w["operands"])
    if k=="and": return all(capacite(genre,x) for x in w["operands"])
    if k=="not": return (w["operand"] or {}).get("kind") in("isSpell","isTriggeredAbility","isActivatedAbility") and not capacite(genre,w["operand"])
    return False
class TurnTree(_Base):
    actif=True
    tient=False
    """Je garde mes cartes jusqu'a la fin de ce tour: rien en phase principale avant mon tour suivant."""
    def __init__(s,e: Any,compte: Any,M: Any,O: Any) -> None:
        super().__init__(e,compte); s.cartes={"me":{c["name"]:c for c in M},"opponent":{c["name"]:c for c in O}}
        s.contres={q:{n:x for n,c in D.items() if (x:=contresort(c))} for q,D in s.cartes.items()}; s.coupes={}; s.journal=None
        s.rapides={}; s.taxes={}; s.lues={}; s.sources={}; s.valeurs={}; s.fonce=False; s.gout={}; s.bras={False:[],True:[]}; s.bras_joue: Any=None; s.suite_jouee=[]; s.hasard=False; s.presse=False; s.arret=None; s.chemin=[]; s.fins=None; s.passees=set(); s.ecart=.3; s.sort=Random(0)
        for q in("me","opponent"):
            s.rapides[q]=[t for t in s.e.replies(q).choices if t.kind in("cast","activate") and t.id not in s.net.aimless and not any(p==f"window:sorcery:{q}" for p,_ in (*t.inputs,*t.reads))]
        s.lance={}
        for q in("me","opponent"):
            for c in s.contres[q]:
                t=s.net.transitions.get(f"cast:{q}:{c}")
                if t is None:                                   # le reseau n'a pas ce lancement: son cout, puis le cimetiere
                    k=parse_cost(s.cartes[q][c].get("manaCost")); pips=dict(k["pips"])
                    t=Transition(f"cast:{q}:{c}~ajoute","cast",side=q,card=c,label=c,inputs=[(f"hand:{q}:{c}",const(1)),(f"hand:{q}",const(1)),*((f"mana:{q}:{x}",const(n)) for x,n in pips.items()),(f"mana:{q}",const(k["total"]))],outputs=[(f"gy:{q}:{c}",const(1)),(f"gy:{q}",const(1))])
                s.lance[q,c]=t
        # un contresort a {X}: un lancement par X, du plus petit au plus grand
        s.lances={(q,c): X for q in("me","opponent") for c in s.contres[q] if (X:=sorted((t for t in s.net.transitions.values() if t.kind=="cast" and t.side==q and t.card==c and "x" in t.provenance and t.id in s.net.asks and t.id.startswith(f"cast:{q}:{c}:n")),key=lambda t:t.provenance["x"]))}
        for (q,c),t in list(s.lance.items()):                      # replique: un lancement par nombre de copies payees
            prix=next((parse_cost((a.get("cost") or {}).get("manaCost")) for r in s.cartes[q][c].get("rules") or [] if (a:=r.get("ability") or {}).get("kind")=="replicate"),None)
            if prix and prix["total"] and t.id in s.net.asks and (q,c) not in s.lances: s.lances[q,c]=Repliques(t,lambda n,t=t,prix=prix: s.replique(t,prix,n))
        for k,X in s.lances.items(): s.lance[k]=X[0]
    autre=staticmethod(lambda q:"opponent" if q=="me" else "me")
    combats=3
    def loin(s,root: Any,m: Any,q: str) -> float:
        """La note apres les prochains combats, chacun bloquant au mieux: ce qu'une menace va faire, pas seulement qu'elle est la."""
        if not s.combats: return s.note(root,m,q)
        k=("L",marking_key(m)); v=s.notes.get(k)
        if v is None:
            e=s.e; m=e.net.settle(m); r=e.result(m,"me")
            if r is None:
                a=e.where(m)[0] or "me"; w=e.block_sets; e.block_sets=2; s.c["lectures"]+=1
                try: r=e._turn(a,m,s.racine(root,m),s.combats,())[0]*(1 if a=="me" else -1)
                finally: e.block_sets=w
            v=s.notes[k]=r
        return v if q=="me" else -v
    # -- un sort en deux morceaux
    def coupe(s,t: Any) -> tuple[Any, Any]:
        if t.id not in s.coupes:
            q=t.side; mien=lambda p:p.split(":")[1:2]==[q] and p.split(":")[0] in("hand","mana","gy","window","storm","once","fired","adventure","exile","landDrops","given","givenAway","givenKept","givenReady","copied","playable","flash","mayCast","offered")
            rend=t.provenance.get("returns") or (); terre={f"lands:{q}",f"perms:{q}",*(f"{z}:{q}:{c}" for z in("bf","tapped") for c in rend)} if rend else set()
            ci=[(p,w) for p,w in t.inputs if mien(p) or p in terre]; ei=[(p,w) for p,w in t.inputs if not mien(p) and p not in terre]
            if t.provenance.get("entryPaid"):                    # la carte defaussee pour entrer: a la resolution, pas au lancement
                for x in [next(a for a in reversed(ci) if a[0]==f"hand:{q}"),*(a for a in ci if a[0]==f"hand:{q}:{t.provenance.get('discards')}")]: ci.remove(x); ei.append(x)
            vie=[(p,w) for p,w in t.outputs if p in(f"lifeLost:{q}",f"lostAtTurn:{q}") and "@alt" in t.id]; storm=[(p,w) for p,w in t.outputs if p.startswith(("storm:","perCast:")) or p.startswith("giveReq:") and p.endswith(":cascade")]
            main=[(p,w) for p,w in t.outputs if rend and p in(f"hand:{q}",*(f"hand:{q}:{c}" for c in rend))]
            tete=[x for x in t.outputs if x in vie or x in storm or x in main]; reste=[x for x in t.outputs if x not in tete]
            s.coupes[t.id]=(replace(t,id=t.id+"~cout",inputs=ci,outputs=tete,resets=[],transfers=[],urgent=False),replace(t,id=t.id+"~effet",inputs=ei,outputs=reste,reads=[],guards=[],generic=None,max_fires=None))
        return s.coupes[t.id]
    def paye(s,m: Any,mv: Any) -> Any:
        """(position une fois le sort annonce et paye, ce qui reste a faire a la resolution)."""
        for x in mv[:-1]: m=s.net.fire(m,x.transition)
        t=s.net.transitions[mv[-1].transition]
        if t.provenance.get("special"): return None,None           # (suspendre: rien ne va sur la pile, personne ne repond)
        plein=s.net.fire(m,t)
        if s.net.waiting(plein): return plein,("attend",t)      # le reseau le garde deja sur la pile
        a,b=s.coupe(t) 
        try: n=s.net.fire(m,a)
        except Exception: return None,None
        # les copies d'un sort a storm sont celles des sorts lances avant lui, comptees a son lancement
        avant={p: const(m.get(p,0)) for p in(f"storm:{q}" for q in s.net.players)}
        if any(p in avant for _,w in(*b.inputs,*b.outputs) for p in w.places()): b=replace(b,inputs=_bind_arcs(b.inputs,avant),outputs=_bind_arcs(b.outputs,avant))
        return n,("effet",t,b)
    def resout(s,m: Any,obj: Any) -> dict[str, float]:
        if s.e.result(m,"me") is not None: return m                # la partie est finie: ce qui reste sur la pile ne se resout pas
        if obj[0]=="attend": return s.net.resolve_held(m)
        t,b=obj[1],obj[2]
        if all(m.get(p,0)>=w.value(m)>0 or w.value(m)<=0 for p,w in b.inputs): return s.net.settle(s.net.fire(m,b))
        return s.net.settle(s.cimetiere(m,t))                   # plus de cible: le sort ne fait rien
    def cimetiere(s,m: Any,t: Any) -> dict[str, float]:
        m=dict(m) 
        if t.kind=="cast" and any(p==f"hand:{t.side}:{t.card}" for p,_ in t.inputs):
            for p in(f"gy:{t.side}:{t.card}",f"gy:{t.side}"): m[p]=m.get(p,0)+1
        return m
    def contre(s,m: Any,obj: Any) -> dict[str, float]:
        t=obj[1]; m=dict(m)
        if obj[0]=="attend":
            for p in s.net.waiting(m): m[p]=0
        return s.net.settle({k:v for k,v in s.cimetiere(m,t).items() if v})
    # -- payer un contresort
    def replique(s,t: Any,prix: Any,n: int) -> Any:
        """`t`, son cout de replique paye n fois (CR 702.56a): n copies, chacune demande son paiement."""
        q=t.side; couts={f"mana:{q}:{x}":k*n for x,k in prix["pips"].items()}; couts[f"mana:{q}"]=sum(prix["pips"].values())*n
        entrees=[(p,Lin(w.const+couts.pop(p),w.terms,w.floor) if p in couts and isinstance(w,Lin) else w) for p,w in t.inputs]+[(p,const(k)) for p,k in couts.items()]
        plus=prix["total"]-sum(prix["pips"].values()); g=t.generic
        if plus: g=(q,Lin(g[1].const+plus*n,g[1].terms,g[1].floor)) if g is not None and isinstance(g[1],Lin) else (q,const(plus*n))
        return replace(t,id=f"{t.id}~replique:{n}",inputs=entrees,generic=g,provenance={**t.provenance,"replicate":n})
    def demande(s,m: Any,q: str,nom: str,t: Any=None) -> float | None:
        """Ce que ce lancement demande de payer dans cette position, None s'il ne demande rien (il contre toujours). Un montant qui
        ne se lit pas ne me donne rien de sur: l'autre paie le mien, et je ne paie pas le sien."""
        fixe=s.contres[q][nom]["taxe"]
        if fixe is None: return None
        t=s.lance[q,nom] if t is None else t; dit=s.net.asks.get(t.id.split("~replique")[0]) if t is not None else None
        if not dit: return float(fixe)
        L=[(n,fois) for si,n,fois in dit if all(COMPARE[op](a.value(m),b.value(m))==vrai for a,op,b,vrai in si)]
        if not L: return None
        if any(n is None for n,_ in L): return 0.0 if q=="me" else INFINI
        return (1+(t.provenance.get("replicate") or 0 if t is not None else 0))*sum(n.value(m)*fois.value(m) for n,fois in L)
    def contrer(s,m: Any,q: str,nom: str,tour: Any) -> tuple[Any, float | None, Any]:
        """(position une fois ce contresort paye, ce qu'il demande a l'autre, son lancement); position None: il ne peut pas etre lance.
        A {X}: le plus petit X que l'autre ne peut pas payer (un plus grand ne fait que couter plus), sinon le plus grand que q peut annoncer."""
        mieux: Any=None; mover=s.e.seat(q).all_my_moves
        for t in s.lances.get((q,nom),()):
            if m.get(f"hand:{q}:{nom}",0)<1 or (v:=mover.with_mana(m,t)) is None: break
            n=m
            for z in v: n=s.net.fire(n,z.transition)
            n=s.net.fire(n,t); k=s.demande(m,q,nom,t); mieux=(n,k,t)
            if k is None or s.taxe(n,s.autre(q),k) is None: break
        if mieux is not None: return mieux
        return s.facon(m,q,nom,tour),s.demande(m,q,nom),None
    def facon(s,m: Any,q: str,nom: str,tour: Any) -> dict[str, float] | None:
        """La position une fois ce contresort paye (le moins cher d'abord: sans mana s'il le peut), None s'il ne peut pas."""
        x=s.contres[q][nom]; r=f"hand:{q}:{nom}"
        if m.get(r,0)<1: return None
        mover=s.e.seat(q).all_my_moves; t=s.lance[q,nom]
        if t is not None:
            v=mover.with_mana(m,t)
            if v is not None:
                n=m
                for z in v: n=s.net.fire(n,z.transition)
                return s.net.fire(n,t)
        for a in x["alt"]:
            if (a.get("condition") or {}).get("kind")=="notYourTurn" and tour==q: continue
            n=dict(m); n[r]-=1; n[f"hand:{q}"]-=1; ok=True
            for c in a["costs"]:
                k=c["kind"]
                if k=="payLife":
                    for p in(f"lifeLost:{q}",f"paid:{q}"): n[p]=n.get(p,0)+1
                elif k=="exileCard":
                    L=[p for p,v in n.items() if v>=1 and p.startswith(f"hand:{q}:") and matches(s.cartes[q].get(p.split(":",2)[2],{}),c.get("where"))]
                    if not L: ok=False; break
                    p=min(L,key=lambda p:(p.split(":",2)[2] in s.contres[q],p)); n[p]-=1; n[f"hand:{q}"]-=1; n[f"exile:{q}"]=n.get(f"exile:{q}",0)+1
                elif k=="returnPermanentToOwnersHand":
                    L=[(z!="tapped",p) for p,v in n.items() if v>=1 for z in[p.split(":")[0]] if z in("bf","tapped") and p.split(":")[1]==q and matches(s.cartes[q].get(p.split(":",2)[2],{}),c["where"]) and f"play:{q}:{p.split(':',2)[2]}" in s.net.transitions]
                    if not L: ok=False; break
                    p=min(L)[1]; nm=p.split(":",2)[2]; n[p]-=1
                    for z in(f"lands:{q}",f"perms:{q}"): n[z]=max(0,n.get(z,0)-1)
                    n[f"hand:{q}"]+=1; n[f"hand:{q}:{nm}"]=n.get(f"hand:{q}:{nm}",0)+1
                else: ok=False; break
            if ok:
                for p in(f"gy:{q}:{nom}",f"gy:{q}"): n[p]=n.get(p,0)+1
                return {k:v for k,v in n.items() if v}
        return None
    def taxe(s,m: Any,q: str,k: float) -> dict[str, float] | None:
        """La position si q paie {k}, None s'il ne peut pas."""
        if k<=0: return m
        if k==INFINI: return None
        k=ceil(k)
        t=s.taxes.get((q,k))
        if t is None:
            t=s.taxes[q,k]=Transition(f"taxe:{q}:{k}","cast",side=q,inputs=[(f"mana:{q}",const(k))])
        n=m
        for _ in range(k):
            if n.get(f"mana:{q}",0)>=k: break
            a=next((x for x in s.e.seat(q).all_my_moves.mana if s.net.enabled(n,x)),None)
            if a is None: return None
            n=s.net.fire(n,a)
        if n.get(f"mana:{q}",0)<k: return None
        n=dict(n); reste=k
        for c in[p for p in n if p.startswith(f"mana:{q}:") and n[p]>0]:
            d=min(reste,n[c]); n[c]-=d; reste-=d
        n[f"mana:{q}"]-=k; return {a:b for a,b in n.items() if b}
    def vise(s,q: str,nom: str,t: Any) -> bool:
        """Le contresort `nom` de q peut-il viser ce sort, ou cette capacite?"""
        x=s.contres[q][nom]
        if t.kind in("trigger","activate"): return x["pile"] and capacite(t.kind,x["ou"])
        return t.kind=="cast" and filtre(s.cartes[t.side].get(t.card,{}),x["ou"])
    # -- ce que chacun croit de la main de l'autre
    def risque(s,q,m,t):
        """Vu par q, qui ne voit pas la main de l'autre: la probabilite que l'autre puisse contrer t."""
        o=s.autre(q) 
        if not s.contres[o]: return 0.0
        n=int(m.get(f"hand:{o}",0)); N=n+int(m.get(f"lib:{o}",0)); K=0; tour=s.e.where(m)[0]
        for c in s.contres[o]:
            k=int(m.get(f"hand:{o}:{c}",0)+m.get(f"lib:{o}:{c}",0))
            if not k or not s.vise(o,c,t): continue
            x=dict(m)
            if x.get(f"hand:{o}:{c}",0)<1: x[f"hand:{o}:{c}"]=1; x[f"hand:{o}"]=x.get(f"hand:{o}",0)+1
            if s.contres[o][c]["alt"] and any(y["kind"]=="exileCard" for a in s.contres[o][c]["alt"] for y in a["costs"]) and n<2 and s.e.seat(o).all_my_moves.with_mana(x,s.lance[o,c]) is None: continue
            y,tx,_=s.contrer(x,o,c,tour)
            if tx is not None and s.taxe(m,q,tx) is not None: continue
            if y is None and not any(y["kind"]=="exileCard" for a in s.contres[o][c]["alt"] for y in a["costs"]): continue
            K+=k
        if K==0 or n==0: return 0.0
        K=min(K,N); return 1-comb(N-K,n)/comb(N,n) if n <= N-K else 1.0
    # -- la pile et la parole
    def annonce(s,q,m,mv,root,prof=0):
        """q lance; l'autre a la parole, puis q, ... jusqu'a deux passes. Rend la position quand la pile est vide."""
        t=s.net.transitions[mv[-1].transition]; n,obj=s.paye(m,mv); s.jouees.add(t.card)
        if n is None: s.c["non coupes"]+=1; x=s.net.settle(s.net.fire(m,t)); return s.net.resolve_held(x) if s.net.waiting(x) else x
        s.c["annonces"]+=1; return s.parole(s.autre(q),n,obj,root,prof)
    def parole(s,r: str,m: Any,obj: Any,root: Any,prof: int) -> Any:
        """r peut repondre a l'objet du dessus, qui est a l'autre."""
        t=obj[1]; q=t.side; laisse=s.resout(m,obj) 
        if prof>=6 or not s.actif or s.presse and not any(m.get(f"hand:{r}:{c}",0)>=1 for c in s.contres[r]): return laisse
        v0=s.loin(root,laisse,r); O=[]; tour=s.e.where(m)[0]
        for c in s.contres[r]:
            if m.get(f"hand:{r}:{c}",0)<1 or not s.vise(r,c,t): continue
            n,tx,_=s.contrer(m,r,c,tour)
            if n is None: continue
            fin=s.taxe(n,q,tx) if tx is not None else None
            v=s.loin(root,s.contre(n,obj),r) if fin is None else -9
            ct=s.lance[r,c]; p=s.risque(r,n,ct) if ct is not None and v>v0 else 0   # il peut contrer mon contresort
            O.append(((1-p)*v+p*s.loin(root,s.resout(n,obj),r) if p else v,c,n,"contre"))
        for mv,ch in s.coups_rapides(r,m) if not s.presse else ():   # `presse`: seuls les contresorts sont lus
            x,ob=s.paye(m,mv)
            if x is None: continue
            y=s.resout(s.resout(x,ob) if ob[0]=="effet" else x,obj); O.append((s.loin(root,y,r),mv[-1].transition,(x,ob),"rapide"))
        b=max(O,key=lambda z:(z[0],z[1]),default=None)
        if any(z[3]=="contre" for z in O): s.c["contresort possible"]+=1
        if b is None or b[0]<=v0+.01: return laisse
        s.c["reponses"]+=1; s.jouees.add(b[1] if b[3]=="contre" else s.net.transitions[b[1]].card)
        if s.journal is not None: s.journal.append(f"{r} repond {b[1]} a {t.id}")
        if b[3]=="contre":
            n=b[2]; ct=s.lance[r,b[1]]; s.c["contresorts"]+=1; s.c["contre un contresort"]+=t.card in s.contres[q] and t.kind=="cast"
            # le contresort est a son tour un sort sur la pile: q a la parole
            return s.parole_contre(q,n,ct,obj,root,prof+1)
        x,ob=b[2]
        n=s.parole(q,x,ob,root,prof+1); return s.resout(n,obj)
    def parole_contre(s,q: str,m: Any,ct: Any,obj: Any,root: Any,prof: int) -> dict[str, float]:
        """q peut contrer le contresort `ct` qui vise son sort `obj`."""
        r=ct.side; perdu=s.contre(m,obj); v0=s.loin(root,perdu,q); O=[]; tour=s.e.where(m)[0]
        if prof<6:
            for c in s.contres[q]:
                if m.get(f"hand:{q}:{c}",0)<1 or not s.vise(q,c,ct): continue
                n,tx,_=s.contrer(m,q,c,tour)
                if n is None or tx is not None and s.taxe(n,r,tx) is not None: continue
                O.append((s.loin(root,s.resout(n,obj),q),c,n))
        b=max(O,key=lambda z:(z[0],z[1]),default=None)
        if b is None or b[0]<=v0+.01: return perdu
        s.c["reponses"]+=1; s.c["contre un contresort"]+=1; s.jouees.add(b[1])
        if s.journal is not None: s.journal.append(f"{q} contre {ct.card} avec {b[1]}")
        # r peut encore contrer ce contresort-la: alors `ct` se resout et `obj` est perdu
        ct2=s.lance[q,b[1]]; n=b[2]; P=[]
        if prof+1<6:
            for c in s.contres[r]:
                if n.get(f"hand:{r}:{c}",0)<1 or not s.vise(r,c,ct2): continue
                x,tx,_=s.contrer(n,r,c,tour)
                if x is None or tx is not None and s.taxe(x,q,tx) is not None: continue
                P.append((s.loin(root,s.contre(x,obj),r),c,x))
        g=s.resout(n,obj); a=max(P,key=lambda z:(z[0],z[1]),default=None)
        if a and a[0]>s.loin(root,g,r)+.01:
            if s.journal is not None: s.journal.append(f"{r} contre {b[1]} avec {a[1]}")
            s.c["reponses"]+=1; s.jouees.add(a[1]); return s.parole_contre(q,a[2],s.lance[r,a[1]],obj,root,prof+2)
        return g
    def pile(s,m: Any,objets: Any,root: Any,ordre: Any) -> Any:
        """La position quand ces objets se sont resolus un par un, le premier d'abord: avant chacun, l'autre joueur peut
        repondre. S'arrete des que quelqu'un a perdu: ce qui reste sur la pile n'y change rien."""
        for obj in objets:
            s.e.check()
            if s.e.result(m,"me") is not None: break
            m=s.pioche(s.parole(s.autre(obj[1].side),m,obj,root,0),ordre)
        return m
    def coups_rapides(s,r: str,m: Any) -> list[Any]:
        k=("r",r,marking_key(m)); L=s.coups.get(k)
        if L is None:
            C=[t for t in s.rapides[r] if t.kind=="activate" or m.get(f"hand:{r}:{t.card}",0)>=1]
            L=s.coups[k]=s.e.replies(r).moves(m,choices=C,forced=False,greedy_only=True) if C else []
        return L
    def fenetre(s,r,m,root):
        """A une etape, pile vide: r a la parole. Il lance un coup rapide si sa note monte."""
        for _ in range(3):
            v0=s.loin(root,m,r); O=[]
            for mv,c in s.coups_rapides(r,m):
                if s.net.waiting(c): c=s.net.resolve_held(c)
                O.append((s.loin(root,c,r),mv[-1].transition,mv))
            b=max(O,key=lambda z:z[:2],default=None)
            if b is None or b[0]<=v0+.01: return m
            if s.journal is not None: s.journal.append(f"{r} joue {b[1]} a {STEPS[s.e.where(m)[1]]}")
            s.c["coups au tour de l'autre"]+=1; m=s.annonce(r,m,b[2],root)
        return m
    # -- un tour
    paires=4
    def ferme(s,m: Any,q: str) -> Any:
        """`m` une fois le tour de q fini: ce qu'il n'a pas joue reste en main, sa pose de terrain et son mana sont perdus."""
        o,i=s.e.where(m)
        if o!=q or i>=STEPS.index("end"): return m
        n=dict(m); n.pop(phase_place(q,STEPS[i]),None); n[phase_place(q,"end")]=1.0
        return n
    def pour_rien(s,root: Any,m: Any,rien: Any) -> float | None:
        """Ce que `m` vaut de plus que `rien` (la meme position, ou je n'ai rien joue), quand l'etape finie il n'en reste que
        mes cartes en moins: le mana est perdu, la suite est la meme. None: il en reste autre chose."""
        a,b=s.passe(m),s.passe(rien)
        if a is None or b is None: return None
        tour={p:b.get(p,0) for p in("storm:me","leftThisTurn:me") if a.get(p,0)!=b.get(p,0)}   # comptes de ce tour-ci: si une carte tenue les lit
        if tour:
            if s.sert({**a,**tour},a,list(tour)): return None
            a={p:v for p,v in {**a,**tour}.items() if v}
        return None if Depense.perdues(a,b) is None else s.note(root,a,"me")-s.note(root,b,"me")
    def acquis(s,root: Any,m: Any,q: str) -> float:
        """La note de q s'il ne joue plus rien ce tour-ci. `note` compte ce qu'il peut encore jouer: les deux ne se
        comparent pas, et ne rien faire y vaudrait autant que poser son terrain."""
        return s.note(root,s.ferme(m,q),q)
    def compte(s,root: Any) -> None:
        """Les parts se comptent depuis `root`: les notes deja lues ne valent que pour une racine qui les compte pareil. Les
        coups possibles d'une position (`vus`) ne dependent d'aucune racine: ils restent d'une decision a l'autre."""
        refuses=tuple(frozenset(s.e.seat(q).all_my_moves.banned) for q in s.net.players)
        if s.compte_de is None or s.compte_de[1]!=refuses: s.vus.clear(); s.coups.clear()
        k=(s.e._root_key(root),refuses)
        if k!=s.compte_de: s.notes.clear(); s.coups.clear(); s.compte_de=k
    def possibles(s,seat: Any,m: Any,k: Any) -> Any:
        P=s.vus.get(k)
        if P is None:
            if len(s.vus)>10000: s.vus.clear()
            seat.all_my_moves.tick=s.e.check; P=s.vus[k]=Possibles(s.net,seat.all_my_moves,m,s.demandes(seat,m))
        return P
    def demandes(s,seat: Any,m: Any) -> Any:
        """Les taxes que l'autre peut demander (un sort contre, sauf si on paie): du mana a garder."""
        q=s.autre(seat.player); L=set(); mover=s.e.seat(q).all_my_moves
        for c in s.contres[q]:
            for t in s.lances.get((q,c)) or (None,):            # a {X}: chaque montant qu'il pourrait annoncer
                if t is not None and mover.with_mana({**m,f"hand:{q}:{c}":1,f"hand:{q}":max(1,m.get(f"hand:{q}",0))},t) is None: break
                k=s.demande(m,q,c,t)
                if k is not None and 0<k<INFINI: L.add(ceil(k))
        return tuple(sorted(L))
    def au_fur(s,seat: Any,m: Any,q: str,root: Any,tout: bool=True) -> Any:
        """`liste`, coup par coup: rend (ce que la transition suivante ajoute, s'il reste des cartes sans aucune note). S'arrete
        avec le temps (`OutOfTime`) sans rien perdre: rappele, il rend ce qui est lu puis continue. Sans `tout`: les coups utiles seulement (`Possibles`)."""
        k=marking_key(m); X=s.coups.get(k)
        if X is None: X=s.coups[k]=[[],0,s.possibles(seat,m,k)]; s.c["positions"]+=1
        L,n,P=X
        if L: yield list(L),n<P.premiers
        while X[1]<(len(P) if tout else P.utiles):
            plus=[]
            for mv,c in P.lire(X[1]):
                c=s.sien(q,m,s.garde(root,c)); plus.append([s.acquis(root,c,q),mv[-1].transition,mv,c,s.note(root,c,q)])
            L+=plus; X[1]+=1; s.c["coups"]+=len(plus)
            yield plus,X[1]<P.premiers
    def liste(s,seat: Any,m: Any,q: str,root: Any) -> Any:
        """Les coups de q a cette position: [note acquise, transition, etapes, position apres, note si le tour continue]."""
        X=s.coups.get(marking_key(m))
        if X is None or X[1]<X[2].utiles:
            for _ in s.au_fur(seat,m,q,root,False): pass
            X=s.coups[marking_key(m)]
        return X[0]
    def deux_temps(s,seat,m,q,root,L,v0):
        """Aucun coup ne rapporte seul: le premier de la meilleure paire (se defausser, puis reanimer), ou None."""
        k=("2",marking_key(m)); r=s.coups.get(k)
        if r is None:
            P=[]
            for x in sorted(L,key=lambda x:(-x[4],x[1]))[:s.paires]:
                if x[3].get(f"drawReq:{q}",0)>=1: continue           # la suite depend des cartes pigees
                y=max((y[0] for y in s.liste(seat,x[3],q,root)),default=None)
                if y is not None and y>v0+.01: P.append((y,x))
            r=s.coups[k]=[max(P,key=lambda p:p[0]) if P else None]; s.c["deux temps"]+=bool(P)
        return r[0]
    def couleurs(s,q: str) -> Any:
        """Ce que vaut un mana de chaque couleur dans le deck de q: la part de ce que ses cartes coutent qu'il peut payer."""
        r=s.valeurs.get(q)
        if r is None:
            C=[(n,parse_cost(c.get("manaCost"))) for n,c in s.cartes[q].items()]; tout=sum(x["total"] for _,x in C); libre=sum(x["generic"] for _,x in C)
            r=s.valeurs[q]={k:(libre+sum(x["pips"].get(k,0) for _,x in C))/tout if tout else 1.0 for k in "WUBRGC"}
        return r
    def reserve(s,m: Any,q: str) -> float:
        """Le mana que q peut encore depenser, celui de sa reserve et celui de ses sources degagees, chacun selon ce que
        sa couleur peut payer dans son deck."""
        C=s.couleurs(q); pre=f"mana:{q}:"
        if q not in s.sources:
            D=s.sources[q]={}
            for t in s.net.transitions.values():
                if t.kind!="mana" or t.side!=q or t.urgent: continue
                pret=next((p for p,_ in t.inputs if p.startswith(f"bf:{q}:")),None)
                if pret is None or any(p.startswith(f"mana:{q}") for p,_ in t.inputs): continue
                D.setdefault(pret,[]).append((t.guards,[(w,C.get(p[len(pre):],C["C"])) for p,w in t.outputs if p.startswith(pre)]))
        v=sum(m.get(pre+k,0)*w for k,w in C.items())
        for pret,L in s.sources[q].items():
            n=m.get(pret,0)
            if n>=1: v+=n*max((sum(w.value(m)*x for w,x in W) for G,W in L if all(g.holds(m) for g in G)),default=0)
        return v
    def rendement(s,q: str) -> Any:
        """Le mana que chaque carte de q rend de plus qu'elle ne coute, lu a la racine (0 quand elle en coute)."""
        k=("R",q); r=s.coups.get(k)
        if r is None:
            r=s.coups[k]={}; C=s.couleurs(q); pre=f"mana:{q}:"; m=s.root
            for t in s.net.transitions.values():
                if t.kind!="cast" or t.side!=q or "@" in t.id: continue
                v=sum(w.value(m)*C.get(p[len(pre):],0) for p,w in t.outputs if p.startswith(pre))
                if v: r[t.card]=max(r.get(t.card,0),v-sum(w.value(m)*C.get(p[len(pre):],0) for p,w in t.inputs if p.startswith(pre))-(max(0,t.generic[1].value(m))*C["C"] if t.generic is not None else 0))
        return r
    def apport(s,m: Any,c: Any,q: str) -> float:
        """Le mana que rendront les cartes que ce coup donne a q: celles qu'il nomme, et la moyenne de sa bibliotheque par carte pigee."""
        R=s.rendement(q); v=0.0
        for x,g in R.items():
            for z in("hand","playable"): d=c.get(f"{z}:{q}:{x}",0)-m.get(f"{z}:{q}:{x}",0); v+=g*d if d>0 else 0
        n=sum(max(0,c.get(p,0)-m.get(p,0)) for p in(f"drawReq:{q}",*(p for p in s.exils if p.split(":")[1]==q)))
        if n: v+=n*sum(g*c.get(f"lib:{q}:{x}",0) for x,g in R.items())/max(1,c.get(f"lib:{q}",0))
        if any(c.get(p,0)>m.get(p,0) and next(iter(T.values())).side==q for p,T in s.dons.items()): v+=sum(g*c.get(f"gy:{q}:{x}",0) for x,g in R.items())/max(1,sum(c.get(f"gy:{q}:{x}",0) for x in R))
        return v
    def elan(s,m: Any,c: Any,q: str,v0: Any=None) -> float:
        """Le mana qu'un coup rapporte a q: ce qui lui en reste de plus, et ce que rendront les cartes qu'il donne. Celui dont
        rien ne vient, ni mana, ni carte, ni permanent, attend la fin: il compte comme s'il prenait tout ce qui reste."""
        v0=s.reserve(m,q) if v0 is None else v0; v=s.reserve(c,q)-v0+s.apport(m,c,q)
        recoit=v>0 or any(c.get(p,0)>m.get(p,0) for p in(f"perms:{q}",f"playable:{q}",f"drawReq:{q}",*s.exils,*s.dons)) or any(v>m.get(p,0) and p.startswith((f"hand:{q}:",f"playable:{q}:",f"lookReq:{q}")) for p,v in c.items())
        return v if recoit else v-v0   # rien ne vient de ce coup: ce qui fait durer le tour passe avant
    def envie(s,x: Any) -> float:
        """La preference de cette partie pour un coup, tiree la premiere fois qu'il se presente."""
        if x not in s.gout: s.gout[x]=s.sort.gauss(0.0,s.ecart)
        return s.gout[x]
    def elans(s,seat: Any,m: Any,q: str) -> Any:
        """Les coups de q a cette position, sans les noter: [transition, etapes, position apres, mana gagne ou perdu, gagne]."""
        k=("F",marking_key(m)); L=s.coups.get(k)
        if L is None:
            P=s.possibles(seat,m,k[1]); L=[]; v0=s.reserve(m,q); i=0; signe=1 if q=="me" else -1
            if P.reste is not None: P.ouvre()
            while i<P.utiles:
                for mv,c in P.lire(i): c=s.sien(q,m,c); L.append((mv[-1].transition,mv,c,s.elan(m,c,q,v0),(s.e.result(c,"me") or 0)*signe>0))
                i+=1
            s.coups[k]=L; s.c["elans"]+=len(L)
        return L
    def reserve_pour(s,L: Any,reste: float) -> Any:
        """Les coups `L` qui laissent de quoi payer le sort que cette partie vise, parmi ceux qu'elle peut payer (`envie`): le
        moins cher d'abord ne garderait jamais le mana du plus gros. Une facon de jouer sur deux n'en vise aucun."""
        if s.bras_joue is None or not s.bras_joue.vise: return L
        S: dict[str, float]={}
        for x in L:
            t=s.net.transitions[x[0]]
            if t.kind=="cast" and x[3]<0: S[t.card]=max(S.get(t.card,-1e9),x[3])
        if not S: return L
        but=max(sorted(S),key=lambda c: s.envie(f"vise {c}"))
        return [x for x in L if x[4] or s.net.transitions[x[0]].card==but and s.net.transitions[x[0]].kind=="cast" or reste+min(0.0,x[3])+S[but]>=-1e-6]
    def fougue(s,seat: Any,m: Any,q: str) -> Any:
        """Le coup suivant d'un tour joue jusqu'au bout: celui qui gagne, sinon celui qui laisse le plus de mana pour la
        suite, a un hasard pres (`gout`, un par coup et par partie), sans depenser celui du sort que la partie vise. Aucun ne ramene a une position deja vue ce tour-ci."""
        L=[x for x in s.elans(seat,m,q) if marking_key(x[2]) not in s.passees]
        if not L: return None
        L=s.reserve_pour(L,s.reserve(m,q)); b=max(L,key=lambda x:(x[4],x[3]+s.envie(x[0]),x[0])); s.passees.add(marking_key(b[2]))
        if s.arret is None and not b[4] and b[3]<=-s.reserve(m,q): s.arret=m   # plus rien ne vient: la, il peut encore tout garder
        return b
    def pres(s,m: Any) -> float:
        """La part de la vie qui reste a l'autre que mon sort le plus fort lui prendrait ici, 1 au plus: si ce tour a passe pres de gagner."""
        if s.fins is None: s.fins=[W for t in s.net.transitions.values() if t.side=="me" and t.kind in("cast","activate") for W in [[w for p,w in t.outputs if p=="lifeLost:opponent"]] if W]
        vie=m.get("startLife:opponent",20)+m.get("lifeGained:opponent",0)-m.get("lifeLost:opponent",0)
        return min(1.0,max((sum(w.value(m) for w in W) for W in s.fins),default=0)/max(1,vie))
    def apprend(s,gagne: bool) -> None:
        b=s.bras_joue; b.gagnees+=gagne; b.parties+=1
        if b.parties==1: s.bras[b.apres].append(b)
    def tente(s,apres: bool) -> None:
        """La facon de jouer (`Bras`) de la prochaine partie: une deja essayee, d'autant plus souvent que ses chances de gagner
        sont bonnes, ou une nouvelle. Chacune tire ses chances selon ce qu'elle a gagne, et la plus haute est jouee. Tant
        qu'aucune n'a gagne, toujours une nouvelle: rejouer celle qui a perdu n'apprend rien de plus."""
        B=s.bras[apres]; neuve=Bras(apres,len(B)%2==1); s.bras_joue=neuve; s.gout=neuve.gout
        if not any(b.gagnees for b in B): return
        n=sum(b.parties for b in B); p=(1+sum(b.gagnees for b in B))/(2+n)
        T=[(s.sort.betavariate(2*p+b.gagnees,2*(1-p)+b.parties-b.gagnees),i) for i,b in enumerate(B)]
        x=max(T)
        if x[0]>s.sort.betavariate(2*p,2*(1-p)): s.bras_joue=B[x[1]]; s.gout=B[x[1]].gout
    def perissable(s,m: Any,q: str) -> bool:
        """Si q a de quoi jouer qui sera perdu s'il ne s'en sert pas: du mana dans sa reserve, une carte en exil a jouer."""
        return m.get(f"mana:{q}",0)>=1 or any(v>=1 and p.startswith(f"playable:{q}:") for p,v in m.items())
    def espere(s,seat: Any,m: Any,q: str,root: Any,x: Any) -> float | None:
        """Ce que vaut en moyenne un coup qui pige (ou exile de quoi jouer): la meilleure suite de chaque carte de la
        bibliotheque, selon la chance qu'elle soit la meilleure de celles qui viennent. None: il ne pige rien."""
        c=x[3]; pige=f"drawReq:{q}"; r=pige if c.get(pige,0)>=1 else next((r for r in s.exils if r.split(":")[1]==q and c.get(r,0)>=1),None)
        if r is None: return None
        k=("E",marking_key(c)); v=s.coups.get(k)
        if v is not None: return v
        prefixe=f"lib:{q}:"; L={p[len(prefixe):]:int(n) for p,n in c.items() if p.startswith(prefixe) and n>=1}; N=sum(L.values()); n=int(min(c[r],N))
        if not n: return None
        rend=sum(v for p,v in c.items() if p.startswith(f"putBackReq:{q}")); base={p:v for p,v in c.items() if p!=r and not p.startswith((f"lookReq:{q}",f"putBackReq:{q}"))}
        base[f"lib:{q}"]=base.get(f"lib:{q}",0)-n; zone=f"hand:{q}" if r==pige else f"exile:{q}"; base[zone]=max(0,base.get(zone,0)+n-rend); V=[]
        for nom,combien in L.items():
            s.e.check(); y=dict(base); y[prefixe+nom]-=1
            for p in (f"hand:{q}:{nom}",) if r==pige else (f"playable:{q}:{nom}",*((f"playableNext:{q}:{nom}",) if r.endswith(":next") else ())): y[p]=y.get(p,0)+1
            y={p:v for p,v in y.items() if v}; ici=("hand" if r==pige else "playable")+f":{q}:{nom}"
            suites=[t for t in seat.all_my_moves.choices if t.kind in PLAYS and t.id not in s.net.aimless and any(p==ici for p,_ in t.inputs)]
            V.append((max([s.acquis(root,y,q),*(s.acquis(root,s.sien(q,y,z),q) for _,z in seat.all_my_moves.moves(y,choices=suites,forced=False,greedy_only=True,larger=False))] if suites else [s.acquis(root,y,q)]),nom,combien))
        v=0.0; mieux=0
        for note,_,combien in sorted(V,key=lambda z:(-z[0],z[1])): v+=note*(comb(N-mieux,n)-comb(N-mieux-combien,n))/comb(N,n); mieux+=combien
        s.coups[k]=v; s.c["pioches esperees"]+=1
        return v
    def pari(s,seat: Any,m: Any,q: str,root: Any,L: Any,v0: float) -> Any:
        """Rien de ce qui est en main ne se sert de ce qui va se perdre: le coup qui pige de quoi s'en servir, si sa moyenne
        vaut mieux que d'en rester la. None sinon."""
        if not s.perissable(m,q): return None
        P=[(v,x) for x in L if (v:=s.espere(seat,m,q,root,x)) is not None and v>v0+.001]
        return max(P,key=lambda p:(p[0],p[1][1]),default=None)
    def tour(s,q,m,root,ordre):
        e=s.e; joue=not(s.tient and q=="me"); seat=e.seat(q); r=s.autre(q)
        for _ in range(400):                                        # (un garde: un tour finit de lui-meme)
            e.check()
            if e.result(m,"me") is not None: return m
            o,i=e.where(m)
            if o!=q: return m
            m=s.pioche(m,ordre)
            if e.result(m,"me") is not None: return m
            if s.fonce and q=="me" and STEPS[i] in("main1","main2"):
                x=s.fougue(seat,m,q)
                if x is None and s.presse and STEPS[i]=="main2": return m
                if x is not None:
                    s.chemin.append((marking_key(m),x[0],len(s.suite_jouee))); s.suite_jouee+=x[1]   # ou chaque coup a ete joue
                    s.hasard=s.hasard or any(v>=1 and p.startswith(REQUESTS) for p,v in x[2].items())
                    t=s.net.transitions[x[0]]; s.trace is not None and s.trace.append((q,x[0],round(x[3],1)))
                    m=s.pioche(x[2] if t.kind=="land" else s.sien(q,m,s.annonce(q,m,x[1],root),x[2].get(f"paid:{q}",0)-m.get(f"paid:{q}",0)),ordre); continue
            if STEPS[i] in("main1","main2") and joue:
                L=s.liste(seat,m,q,root); v0=s.acquis(root,m,q); B=sorted((x for x in L if x[0]>v0+(0 if s.net.transitions[x[1]].kind=="land" else .001)),key=lambda x:(-x[0],x[1])); b=None
                for x in B:                                         # le risque d'etre contre, vu sans la main de l'autre
                    if b is not None and x[0]<=b[0]: break           # (un contre n'ajoute rien: les suivants valent moins)
                    t=s.net.transitions[x[1]]; v=x[0]
                    if s.actif and t.kind=="cast":
                        n,obj=s.paye(m,x[2]); p=s.risque(q,n,t) if n is not None else 0
                        if p: v=(1-p)*v+p*s.acquis(root,s.contre(n,obj),q)
                    if v>v0+(0 if t.kind=="land" else .001) and (b is None or v>b[0]): b=(v,x)
                if b is None and s.paires: b=s.deux_temps(seat,m,q,root,L,v0)
                if b is None: b=s.pari(seat,m,q,root,L,v0)
                if b:
                    x=b[1]; t=s.net.transitions[x[1]]; s.trace is not None and s.trace.append((q,x[1],round(b[0],3)))
                    m=s.pioche(x[3] if t.kind=="land" else s.sien(q,m,s.annonce(q,m,x[2],root),x[3].get(f"paid:{q}",0)-m.get(f"paid:{q}",0)),ordre); continue
                if STEPS[i]=="main2": joue=False
            if i==ATTACKS:
                p=s.net.transitions.get(f"pass:{q}:declareAttackers"); O=[]
                if p is not None and s.net.enabled(m,p): O.append(s.net.settle(s.net.fire(m,p)))
                a=seat.all_out_attack(m)
                if a: O.append(a[1])
                if O:
                    # (pour gagner ce tour-ci, tout ce qui attaque ajoute: aucun autre partage ne ferait plus)
                    x=O[-1] if len(O)==1 or s.fonce and q=="me" else max(O,key=lambda x:s.note(root,_Base.combat(s,q,x,root,ordre),q)); m=s.combat(q,x,root,ordre)
                    if s.fonce and a: s.suite_jouee+=a[0]
                    continue
            elif s.actif and STEPS[i] in("upkeep","draw","end"): m=s.pioche(s.fenetre(r,m,root),ordre)
            n=s.passe(m)
            if n is None: s.c["bloque "+q+" "+STEPS[i]]+=1; s.coince=m; return m
            if s.fonce and q=="me": s.suite_jouee.append(Step(s.passage(m).id))
            m=n
        return m
    def combat(s,q,m,root,ordre):
        """L'attaque est declaree: l'autre a la parole, puis q, avant les blocs."""
        if s.actif and s.e.where(m)[0]==q: m=s.fenetre(s.autre(q),m,root); m=s.fenetre(q,m,root)
        return _Base.combat(s,q,m,root,ordre)
    def liseuses(s,places: Any) -> Any:
        """Les transitions dont une condition, un cout ou un nombre lit une de ces places."""
        L={}
        for p in places:
            if p not in s.lues:
                s.lues[p]=[t for t in s.net.transitions.values() if any(a==p for a,_ in (*t.inputs,*t.reads)) or any(g.place==p for g in t.guards)
                           or any(p in w.places() for w in (*(w for _,w in (*t.inputs,*t.reads,*t.outputs)),*((t.generic[1],) if t.generic is not None else ()),*(g.rhs for g in t.guards)))]
            L.update((t.id,t) for t in s.lues[p])
        return L.values()
    def sert(s,m: Any,n: Any,plus: Any) -> bool:
        """Si ce que `n` a de plus que `m` dans les places `plus` (le cimetiere, les sorts lances ce tour-ci) change ce qu'une
        carte tenue peut faire: un seuil, un cout, une cible, un nombre."""
        for t in s.liseuses(plus):
            if t.card and not any(m.get(f"{z}:{t.side}:{t.card}",0)>=1 for z in("hand","playable","gy","bf","tapped","new")) and not n.get(f"gy:{t.side}:{t.card}",0): continue
            if t.kind=="pass": continue
            a,b=(all(g.holds(x) for g in t.guards) and all(x.get(p,0)>=w.value(x) for p,w in (*t.inputs,*t.reads) if p.startswith("gy:")) for x in (m,n))
            if a!=b: return True
            w=[x for _,x in (*t.inputs,*t.reads,*t.outputs)]+([t.generic[1]] if t.generic is not None else [])
            if a and any(x.value(m)!=x.value(n) for x in w): return True
        return False
    def depart(s,l): return l
    def suite(s,line: Any,root: Any,tirage: Any,tours: int,tient: bool = False) -> Partie:
        """La partie ou mon coup est rejoue depuis la racine, avec les reponses possibles, puis les tours suivants."""
        P=Partie(s,root,lambda: s.rejoue(line,root,tirage,P.etapes),tours,tient); return P
    def rejoue(s,line: Any,root: Any,tirage: Any,etapes: Any) -> Any:
        """Mon coup depuis la racine, les reponses comprises. `etapes`: la position apres chaque transition jouee."""
        m,ordre=s.melange(root,tirage); etapes.clear()
        m=s.pioche(m,ordre); mv=[]
        for x in line.steps:
            t=s.net.transitions[x.transition]
            if t.kind in("draw","trigger"): continue                # deja faits, avec la carte tiree
            if t.kind=="mana": mv.append(x); continue
            if t.kind in("cast","activate"):
                y=m; bon=True
                for z in mv:
                    if not s.net.enabled(y,s.net.transitions[z.transition]): bon=False; break
                    y=s.net.fire(y,z.transition)
                if not bon or not s.net.enabled(y,t): break
                m=s.pioche(s.sien("me",m,s.annonce("me",m,(*mv,x),root)),ordre); mv=[]; etapes.append(m); continue
            bon=True
            for z in(*mv,*[x]*max(1,getattr(x,"times",1) or 1)):
                if not s.net.enabled(m,s.net.transitions[z.transition]): bon=False; break
                m=s.sien("me",m,s.net.fire(m,z.transition))
            mv=[]
            if not bon: break
            if t.kind!="attack": m=s.pioche(s.net.settle(m),ordre)
            etapes.append(m)
        return m,ordre
    def melange(s,m: Any,tirage: Any) -> tuple[dict[str, float], dict[str, list[str]]]:
        """La position avec les cartes cachees de ce tirage."""
        cartes,ordre=tirage; m=dict(m)
        for p,n in cartes.items(): m[p]=m.get(p,0)+n
        s.base=s.anonymes(m)
        return m,{k:list(v) for k,v in ordre.items()}
    def entre(s,m: Any,root: Any,ordre: Any) -> Any:
        """La position d'ou les tours se jouent: ce qui attend est resolu, un combat declare va jusqu'a sa fin."""
        ordre={k:list(v) for k,v in ordre.items()}; m=s.pioche(s.net.settle(m),ordre); o,i=s.e.where(m)
        if len(s.notes)>20000: s.notes.clear()
        if len(s.coups)>10000: s.coups.clear()
        if i>ATTACKS and i<=ATTACKS+1: m=s.combat(o,m,root,ordre)
        return m,ordre
    def tours(s,m: Any,root: Any,ordre: Any,tours: int) -> tuple[float, int]:
        """Joue la fin de ce tour, puis les suivants: `tours` en tout."""
        P=Partie(s,root,lambda: (m,ordre),tours)
        while P.avance(): pass
        return P.valeurs()[-1],len(P.bouts)
