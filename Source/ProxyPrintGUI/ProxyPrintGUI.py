'''
ProxyPrintGUI.py
Created on 2026-08-24 by Kale Stahl
Last Updated on 2026-08-24 by Kale Stahl
'''

import tkinter as tk
import UserInterface


def main():
    """
    Starts the ProxyPrintGUI application.

    Returns
    -------
    None
    """
    root = tk.Tk()
    app = UserInterface.UserInterface(root)
    app.uxInitialize()


if __name__ == "__main__":
    main()