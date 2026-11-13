"""Spike technique iCloud CalDAV (Phase 3).

Ce script se connecte à iCloud via la librairie `caldav`, découvre
les calendriers, teste le support des sync-tokens et extrait des événements
de manière sécurisée (sans afficher les titres, descriptions ou participants).

Utilisation:
1. Créez un calendrier de test dans iCloud avec divers types d'événements
   (récurrent, all-day, avec fuseau, etc.)
2. Définissez les variables d'environnement ICLOUD_USER et ICLOUD_PASSWORD
3. Exécutez : uv run python tests/spike/icloud_spike.py
"""

import logging
import os
import sys
from urllib.parse import urlparse

import caldav
import icalendar

# Configuration du logging très stricte pour éviter de fuiter des données
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("caluna.spike")

def redact_component(component: icalendar.cal.Component) -> str:
    """Retourne une version expurgée d'un composant iCalendar."""
    safe_fields = {
        "UID", "DTSTART", "DTEND", "RRULE", "RDATE", "EXDATE", 
        "RECURRENCE-ID", "STATUS", "SEQUENCE", "LAST-MODIFIED",
        "CREATED", "DTSTAMP", "TRANSP", "CLASS"
    }
    
    redacted_lines = []
    redacted_lines.append(f"BEGIN:{component.name}")
    
    for name, value in component.items():
        if name in safe_fields:
            # Formatage basique pour l'affichage (ne gère pas tous les cas icalendar, 
            # mais suffisant pour l'inspection visuelle du spike)
            if hasattr(value, "to_ical"):
                val_str = value.to_ical().decode('utf-8').replace('\r\n', ' ')
            else:
                val_str = str(value)
            redacted_lines.append(f"{name}: {val_str}")
        else:
            redacted_lines.append(f"{name}: [REDACTED]")
            
    for subcomponent in component.subcomponents:
        redacted_lines.append(redact_component(subcomponent))
        
    redacted_lines.append(f"END:{component.name}")
    return "\n".join(redacted_lines)

def run_spike():
    username = os.environ.get("ICLOUD_USER")
    password = os.environ.get("ICLOUD_PASSWORD")
    
    if not username or not password:
        logger.error("Veuillez définir ICLOUD_USER et ICLOUD_PASSWORD (app-specific password).")
        sys.exit(1)
        
    logger.info("Tentative de connexion à iCloud CalDAV...")
    
    client = caldav.DAVClient(
        url="https://caldav.icloud.com/",
        username=username,
        password=password
    )
    
    try:
        principal = client.principal()
        logger.info(f"Authentification réussie. Principal URL: {principal.url}")
        
        calendars = principal.calendars()
        logger.info(f"{len(calendars)} calendriers découverts.")
        
        if not calendars:
            logger.warning("Aucun calendrier trouvé.")
            return
            
        print("\n--- Liste des calendriers ---")
        for i, cal in enumerate(calendars):
            print(f"[{i}] Nom: {cal.name}")
            print(f"    URL: {cal.url}")
            print(f"    ID stable (basename): {os.path.basename(urlparse(str(cal.url)).path)}")
            
        print("\nVeuillez entrer le numéro du calendrier de test à inspecter (ou Entrée pour quitter):")
        choice = input("> ")
        if not choice.strip().isdigit() or int(choice) >= len(calendars):
            return
            
        test_cal = calendars[int(choice)]
        logger.info(f"Inspection du calendrier: {test_cal.url}")
        
        # Test du sync-token
        print("\n--- Test Sync-Token ---")
        try:
            sync_result = test_cal.objects_by_sync_token()
            sync_token = sync_result.sync_token
            logger.info(f"Sync-token supporté ! Token initial: {sync_token}")
            logger.info(f"Nombre d'objets retournés par le sync initial: {len(sync_result.objects)}")
        except Exception as e:
            logger.error(f"Le sync-token n'est pas supporté ou a échoué: {e}")
            sync_result = None
            
        # Récupération des événements (les 10 premiers pour éviter d'inonder la console)
        print("\n--- Test des événements (10 max) ---")
        events = test_cal.events()
        logger.info(f"{len(events)} événements totaux trouvés dans le calendrier.")
        
        for i, event in enumerate(events[:10]):
            print(f"\n--- Événement {i+1} ---")
            print(f"URL (href): {event.url}")
            print(f"ETag: {event.etag}")
            
            try:
                ical_data = event.data
                cal_component = icalendar.Calendar.from_ical(ical_data)
                
                # Chercher le composant VEVENT principal
                for component in cal_component.walk('VEVENT'):
                    print("Contenu (expurgé):")
                    print(redact_component(component))
                    
                    # Détection sommaire des caractéristiques pour le spike
                    has_rrule = 'RRULE' in component
                    has_rec_id = 'RECURRENCE-ID' in component
                    has_tz = any(isinstance(v, icalendar.prop.vDDDTypes) and hasattr(v.dt, 'tzinfo') and v.dt.tzinfo is not None for k, v in component.items() if k in ('DTSTART', 'DTEND'))
                    
                    print("\nCaractéristiques détectées:")
                    print(f"- Récurrent (RRULE): {'Oui' if has_rrule else 'Non'}")
                    print(f"- Exception (RECURRENCE-ID): {'Oui' if has_rec_id else 'Non'}")
                    print(f"- Fuseau horaire explicite: {'Oui' if has_tz else 'Non'}")
                    
                    break # On s'arrête au premier VEVENT
                    
            except Exception as e:
                logger.error(f"Erreur lors de l'analyse de l'événement {event.url}: {e}")
                
    except Exception as e:
        logger.error(f"Erreur générale du spike: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    run_spike()
